"""Crawl history of the uk-agents property crawler: when each pass ran and what it found per site.

Reads the crawler's SQLite database (``seen.db``, the same file as the Properties stat)
strictly read-only. The tables are owned by uk-agents ``property_crawler/seen_store.py``
(see its README, "Crawl history"):

    crawl_runs(id, started_at, finished_at, status 'running'|'ok'|'stopped'|'failed', error)
    crawl_run_sites(run_id, site, status 'ok'|'blocked'|'skipped'|'error',
                    pages, found, new, indexed, detail)
"""

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .base import Stat, StatUnavailable
from .properties import _db_path, _iso

RUNS_SHOWN = 60                      # passes in the chart and table
SITE_WINDOW_DAYS = 30                # per-site totals
STALE_RUNNING = timedelta(hours=6)   # a pass "running" longer than this died without finishing


def _parse(ts: str | None) -> datetime | None:
    return datetime.fromisoformat(ts) if ts else None


class CrawlerStat(Stat):
    id = "crawler"
    title = "Crawler"
    description = "When the property crawler ran and how many listings it found on each site"

    def __init__(self, db_path: Path | None = None, now: datetime | None = None):
        self._db_path = db_path
        self._now = now

    def _clock(self) -> datetime:
        return self._now or datetime.now(timezone.utc)

    def _connect(self) -> sqlite3.Connection:
        path = self._db_path or _db_path()
        if not path.exists():
            raise StatUnavailable(f"Property crawler database not found at {path}")
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)   # never write to it
        conn.row_factory = sqlite3.Row
        try:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        except sqlite3.Error as e:
            conn.close()
            raise StatUnavailable(f"Could not read the property crawler database: {e}") from e
        if not {"crawl_runs", "crawl_run_sites"} <= tables:
            conn.close()
            raise StatUnavailable("The property crawler doesn't record its passes yet — "
                                  "update uk-agents and let the crawler run once.")
        return conn

    def build(self) -> dict:
        now = self._clock()
        since = _iso(now - timedelta(days=SITE_WINDOW_DAYS))
        try:
            with self._connect() as conn:
                runs = [dict(r) for r in conn.execute(
                    "SELECT id, started_at, finished_at, status, error FROM crawl_runs "
                    "ORDER BY started_at DESC, id DESC LIMIT ?", (RUNS_SHOWN,))]
                by_run: dict[int, list[dict]] = {}
                if runs:
                    marks = ",".join("?" * len(runs))
                    for r in conn.execute(
                            f"SELECT run_id, site, status, pages, found, new, indexed, detail "
                            f"FROM crawl_run_sites WHERE run_id IN ({marks}) ORDER BY site",
                            [r["id"] for r in runs]):
                        row = dict(r)
                        by_run.setdefault(row.pop("run_id"), []).append(row)
                per_site = [dict(r) for r in conn.execute(
                    """SELECT s.site, COUNT(*) AS passes, SUM(s.found) AS found, SUM(s.new) AS new,
                              SUM(s.indexed) AS indexed, SUM(s.pages) AS pages,
                              SUM(s.status = 'blocked') AS blocked, SUM(s.status = 'error') AS errors
                       FROM crawl_run_sites s JOIN crawl_runs r ON r.id = s.run_id
                       WHERE r.started_at >= ? GROUP BY s.site ORDER BY found DESC, s.site""",
                    (since,))]
                window = conn.execute(
                    "SELECT COUNT(*) AS passes, SUM(status = 'failed') AS failed FROM crawl_runs "
                    "WHERE started_at >= ?", (since,)).fetchone()
                week = conn.execute(
                    "SELECT COALESCE(SUM(s.new), 0) FROM crawl_run_sites s JOIN crawl_runs r ON r.id = s.run_id "
                    "WHERE r.started_at >= ?", (_iso(now - timedelta(days=7)),)).fetchone()[0]
        except sqlite3.Error as e:
            raise StatUnavailable(f"Could not read the property crawler database: {e}") from e

        for run in runs:
            run["sites"] = by_run.get(run["id"], [])
            run["found"] = sum(s["found"] for s in run["sites"])
            run["new"] = sum(s["new"] for s in run["sites"])
            started, finished = _parse(run["started_at"]), _parse(run["finished_at"])
            run["duration_s"] = round((finished - started).total_seconds()) if finished else None
            if run["status"] == "running" and now - started > STALE_RUNNING:
                run["status"] = "interrupted"
        runs.reverse()   # oldest first, as the chart reads left to right

        # Every site seen in the shown passes or the window, in a fixed (alphabetical) order, so a
        # site keeps its colour whichever passes are shown
        sites = sorted({s["site"] for r in runs for s in r["sites"]} | {s["site"] for s in per_site})
        last = runs[-1] if runs else None
        tiles = [
            {"label": "Last pass", "value": last["started_at"] if last else "Never", "format": "time" if last else "text",
             "note": self._describe(last) if last else "The crawler hasn't run since it started recording passes"},
            {"label": "Found last pass", "value": last["found"] if last else 0, "format": "int",
             "note": f"{last['new']} new" if last else None},
            {"label": "New listings · 7 days", "value": week, "format": "int", "note": None},
            {"label": f"Passes · {SITE_WINDOW_DAYS} days", "value": window["passes"] or 0, "format": "int",
             "note": f"{window['failed']} failed" if window["failed"] else "none failed"},
        ]
        return {
            "view": "crawler",
            "tiles": tiles,
            "charts": [],
            "sites": sites,
            "runs": runs,
            "per_site": per_site,
            "window_days": SITE_WINDOW_DAYS,
            "note": "Times in your local time zone. Found = listings on the pages read; "
                    "new = never seen before.",
        }

    @staticmethod
    def _describe(run: dict) -> str:
        if run["status"] == "running":
            return "running now"
        text = {"ok": "finished", "stopped": "stopped early", "failed": "failed",
                "interrupted": "never finished"}.get(run["status"], run["status"])
        if run["duration_s"] is not None:
            m, s = divmod(run["duration_s"], 60)
            text += f" in {m} min {s:02d} s" if m else f" in {s} s"
        return text
