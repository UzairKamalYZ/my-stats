"""Crawl history of the uk-agents property crawler: when each pass ran and what it found per site.

Reads the crawler's SQLite database (``seen.db``, the same file as the Properties stat)
strictly read-only. The tables are owned by uk-agents ``property_crawler/seen_store.py``
(see its README, "Crawl history"):

    crawl_runs(id, started_at, finished_at, status 'running'|'ok'|'stopped'|'failed', error)
    crawl_run_sites(run_id, site, status 'ok'|'blocked'|'skipped'|'error',
                    pages, found, new, indexed, detail)

"Run crawler now" writes the crawler's request file (``run-now`` next to ``seen.db``, or
``CRAWLER_REQUEST_FILE``); the running crawler service picks it up within a second and starts
a pass, unless its last pass started less than the cooldown ago (README "When it runs"). That
file is the only thing this app ever writes for the crawler.
"""

import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .base import Stat, StatUnavailable
from .properties import _db_path, _iso

RUNS_SHOWN = 60                      # passes in the chart and table
SITE_WINDOW_DAYS = 30                # per-site totals
STALE_RUNNING = timedelta(hours=6)   # a pass "running" longer than this died without finishing
PICKUP_GRACE = timedelta(minutes=2)  # a request still waiting after this: the crawler isn't running


def _cooldown(env: str = "CRAWLER_REQUEST_COOLDOWN_MINUTES") -> timedelta:
    # Same setting name and default as the crawler's own (CRAWLER_REQUEST_COOLDOWN_MINUTES)
    return timedelta(minutes=int(os.environ.get(env) or 15))


class CrawlerBusy(Exception):
    """A run can't be requested right now (message is shown to the user)."""


def _parse(ts: str | None) -> datetime | None:
    return datetime.fromisoformat(ts) if ts else None


class CrawlerStat(Stat):
    """A crawler that records its passes in crawl_runs / crawl_run_sites and takes a ``run-now`` file.
    Subclasses (e.g. the Colruyt price crawler) only change where its database is and the wording."""
    id = "crawler"
    title = "Crawler"
    description = "When the property crawler ran and how many listings it found on each site"
    crawler_name = "property crawler"
    request_env = "CRAWLER_REQUEST_FILE"
    cooldown_env = "CRAWLER_REQUEST_COOLDOWN_MINUTES"
    found_label = "Found last pass"
    new_label = "New listings"
    new_word = "new"
    chart_title = "Listings found per pass"
    note = "Times in your local time zone. Found = listings on the pages read; new = never seen before."

    def __init__(self, db_path: Path | None = None, now: datetime | None = None,
                 request_file: Path | None = None):
        self._db_path = db_path
        self._now = now
        self._request_file = request_file

    def _default_db(self) -> Path:
        return _db_path()

    def _db(self) -> Path:
        return self._db_path or self._default_db()

    def _request_path(self) -> Path:
        if self._request_file:
            return self._request_file
        if os.environ.get(self.request_env):
            return Path(os.environ[self.request_env]).expanduser()
        return self._db().parent / "run-now"

    def _clock(self) -> datetime:
        return self._now or datetime.now(timezone.utc)

    def _connect(self) -> sqlite3.Connection:
        path = self._db()
        if not path.exists():
            raise StatUnavailable(f"{self.crawler_name.capitalize()} database not found at {path}")
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)   # never write to it
        conn.row_factory = sqlite3.Row
        try:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        except sqlite3.Error as e:
            conn.close()
            raise StatUnavailable(f"Could not read the {self.crawler_name} database: {e}") from e
        if not {"crawl_runs", "crawl_run_sites"} <= tables:
            conn.close()
            raise StatUnavailable(f"The {self.crawler_name} doesn't record its passes yet — "
                                  "update it and let it run once.")
        return conn

    def build(self) -> dict:
        now = self._clock()
        since = _iso(now - timedelta(days=SITE_WINDOW_DAYS))
        try:
            with self._connect() as conn:
                # trigger was added later: a crawler from before it ran only on its schedule
                has_trigger = any(r["name"] == "trigger" for r in conn.execute("PRAGMA table_info(crawl_runs)"))
                trigger = "trigger" if has_trigger else "'schedule'"
                runs = [dict(r) for r in conn.execute(
                    f"SELECT id, started_at, finished_at, status, error, {trigger} AS trigger FROM crawl_runs "
                    f"ORDER BY started_at DESC, id DESC LIMIT ?", (RUNS_SHOWN,))]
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
            raise StatUnavailable(f"Could not read the {self.crawler_name} database: {e}") from e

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
            {"label": self.found_label, "value": last["found"] if last else 0, "format": "int",
             "note": f"{last['new']} {self.new_word}" if last else None},
            {"label": f"{self.new_label} · 7 days", "value": week, "format": "int", "note": None},
            {"label": f"Passes · {SITE_WINDOW_DAYS} days", "value": window["passes"] or 0, "format": "int",
             "note": f"{window['failed']} failed" if window["failed"] else "none failed"},
        ]
        return {
            "view": "crawler",
            "control": self._control(last, now),
            "tiles": tiles,
            "charts": [],
            "sites": sites,
            "runs": runs,
            "per_site": per_site,
            "window_days": SITE_WINDOW_DAYS,
            "note": self.note,
            "chart_title": self.chart_title,
        }

    # --- run now ---------------------------------------------------------------

    def _control(self, last: dict | None, now: datetime) -> dict:
        """Whether "Run crawler now" can be pressed, and what to say beside it.
        state: idle | requested | running | cooldown | not_picked_up."""
        path = self._request_path()
        try:
            requested = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
        except OSError:
            requested = None
        if last and last["status"] == "running":
            return {"state": "running", "can_run": False, "since": last["started_at"]}
        if requested and (last is None or requested > _parse(last["started_at"])):
            if now - requested < PICKUP_GRACE:
                return {"state": "requested", "can_run": False, "since": _iso(requested)}
            return {"state": "not_picked_up", "can_run": True, "since": _iso(requested)}
        if last and now - _parse(last["started_at"]) < _cooldown(self.cooldown_env):
            return {"state": "cooldown", "can_run": False,
                    "until": _iso(_parse(last["started_at"]) + _cooldown(self.cooldown_env))}
        return {"state": "idle", "can_run": True}

    def request_run(self) -> dict:
        """Ask the crawler service to start a pass now. Raises CrawlerBusy if it can't be asked."""
        data = self.build()   # raises StatUnavailable when the crawler's database isn't there
        control = data["control"]
        if not control["can_run"]:
            raise CrawlerBusy({
                "running": "The crawler is already running.",
                "requested": "A run was just requested — the crawler starts it within a few seconds.",
                "cooldown": "The crawler ran less than "
                            f"{int(_cooldown(self.cooldown_env).total_seconds() // 60)} minutes ago — try again later.",
            }.get(control["state"], "The crawler can't be started right now."))
        path = self._request_path()
        tmp = path.with_name(path.name + ".tmp")
        try:
            tmp.write_text(json.dumps({"requested_at": _iso(self._clock()), "by": "my-stats"}))
            tmp.replace(path)    # appears whole, never half-written
        except OSError as e:
            raise StatUnavailable(f"Could not write the run request {path}: {e}") from e
        return {"state": "requested", "can_run": False, "since": _iso(self._clock())}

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
