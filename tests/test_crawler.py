import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.stats.base import StatUnavailable
from app.stats.crawler import CrawlerBusy, CrawlerStat

NOW = datetime(2026, 11, 26, 14, 0, tzinfo=timezone.utc)

# As uk-agents property_crawler/seen_store.py creates them
SCHEMA = """
CREATE TABLE crawl_runs (id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT NOT NULL, finished_at TEXT,
                         status TEXT NOT NULL, error TEXT);
CREATE TABLE crawl_run_sites (run_id INTEGER NOT NULL, site TEXT NOT NULL, status TEXT NOT NULL,
                              pages INTEGER NOT NULL, found INTEGER NOT NULL, new INTEGER NOT NULL,
                              indexed INTEGER NOT NULL, detail TEXT, PRIMARY KEY (run_id, site));
"""

RUNS = [
    # id, started, finished, status, error
    (1, "2026-10-01T03:30:00+00:00", "2026-10-01T03:40:00+00:00", "ok", None),    # outside the 30 days
    (2, "2026-11-25T03:30:00+00:00", "2026-11-25T03:42:05+00:00", "ok", None),
    (3, "2026-11-25T12:00:00+00:00", None, "running", None),                       # died: interrupted
    (4, "2026-11-26T03:30:00+00:00", "2026-11-26T03:31:00+00:00", "failed", "OSError: disk"),
    (5, "2026-11-26T12:00:00+00:00", "2026-11-26T12:09:30+00:00", "ok", None),
]
SITES = [
    # run, site, status, pages, found, new, indexed, detail
    (1, "immoweb", "ok", 3, 99, 99, 99, None),
    (2, "immoweb", "ok", 3, 10, 4, 4, None),
    (2, "erahome", "ok", 5, 50, 20, 18, None),
    (5, "immoweb", "ok", 2, 8, 3, 3, None),
    (5, "erahome", "blocked", 1, 0, 0, 0, "HTTP 403"),
]


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "seen.db"
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    conn.executemany("INSERT INTO crawl_runs VALUES (?, ?, ?, ?, ?)", RUNS)
    conn.executemany("INSERT INTO crawl_run_sites VALUES (?, ?, ?, ?, ?, ?, ?, ?)", SITES)
    conn.commit()
    conn.close()
    return path


def test_runs_are_oldest_first_with_per_site_counts_and_durations(db):
    d = CrawlerStat(db, now=NOW).build()
    assert d["view"] == "crawler"
    assert [r["id"] for r in d["runs"]] == [1, 2, 3, 4, 5]
    second = d["runs"][1]
    assert (second["found"], second["new"], second["duration_s"]) == (60, 24, 725)
    assert [s["site"] for s in second["sites"]] == ["erahome", "immoweb"]
    assert d["runs"][2]["status"] == "interrupted" and d["runs"][2]["duration_s"] is None
    assert d["runs"][3]["error"] == "OSError: disk"


def test_sites_keep_a_fixed_alphabetical_order(db):
    assert CrawlerStat(db, now=NOW).build()["sites"] == ["erahome", "immoweb"]


def test_per_site_totals_cover_the_last_30_days(db):
    per_site = {s["site"]: s for s in CrawlerStat(db, now=NOW).build()["per_site"]}
    assert (per_site["immoweb"]["found"], per_site["immoweb"]["new"], per_site["immoweb"]["passes"]) == (18, 7, 2)
    assert per_site["erahome"]["blocked"] == 1


def test_tiles_show_the_last_pass_first(db):
    tiles = CrawlerStat(db, now=NOW).build()["tiles"]
    assert tiles[0] == {"label": "Last pass", "value": "2026-11-26T12:00:00+00:00", "format": "time",
                        "note": "finished in 9 min 30 s"}
    assert tiles[1]["value"] == 8 and tiles[1]["note"] == "3 new"
    assert tiles[2]["value"] == 27                                   # new in the last 7 days
    assert tiles[3]["value"] == 4 and tiles[3]["note"] == "1 failed"


def test_a_recent_running_pass_stays_running(db):
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO crawl_runs (started_at, status) VALUES ('2026-11-26T13:55:00+00:00', 'running')")
    conn.commit()
    conn.close()
    d = CrawlerStat(db, now=NOW).build()
    assert d["runs"][-1]["status"] == "running"
    assert d["tiles"][0]["note"] == "running now"


def test_no_passes_yet(tmp_path):
    path = tmp_path / "seen.db"
    sqlite3.connect(path).executescript(SCHEMA)
    d = CrawlerStat(path, now=NOW).build()
    assert d["runs"] == [] and d["per_site"] == [] and d["sites"] == []
    assert d["tiles"][0]["value"] == "Never"


def test_missing_database_or_tables_is_unavailable(tmp_path):
    with pytest.raises(StatUnavailable, match="not found"):
        CrawlerStat(tmp_path / "nope.db").build()
    old = tmp_path / "old.db"
    sqlite3.connect(old).execute("CREATE TABLE listings (id TEXT)")
    with pytest.raises(StatUnavailable, match="doesn't record its passes"):
        CrawlerStat(old).build()


def test_the_database_is_opened_read_only(db):
    before = db.read_bytes()
    CrawlerStat(db, now=NOW).build()
    assert db.read_bytes() == before


def test_api_serves_the_crawler_section(db, monkeypatch):
    monkeypatch.setenv("PROPERTIES_DB", str(db))
    client = TestClient(app)
    assert any(s["id"] == "crawler" for s in client.get("/api/stats").json())
    d = client.get("/api/stats/crawler").json()
    assert d["ok"] and d["title"] == "Crawler" and len(d["runs"]) == 5


# --- run now ------------------------------------------------------------------

def _stat(db, now=NOW):
    return CrawlerStat(db, now=now, request_file=db.parent / "run-now")


def test_run_now_writes_the_request_file_next_to_the_database(db):
    # the last pass (12:00) is two hours old: past the 15-minute cooldown
    assert _stat(db).build()["control"] == {"state": "idle", "can_run": True}
    assert _stat(db).request_run()["state"] == "requested"
    assert json.loads((db.parent / "run-now").read_text())["by"] == "my-stats"


def test_a_fresh_request_disables_the_button_until_the_crawler_takes_it(db):
    request = db.parent / "run-now"
    request.write_text("{}")
    written = datetime.fromtimestamp(request.stat().st_mtime, timezone.utc)
    control = _stat(db, now=written + timedelta(seconds=30)).build()["control"]
    assert control["state"] == "requested" and not control["can_run"]
    with pytest.raises(CrawlerBusy):
        _stat(db, now=written + timedelta(seconds=30)).request_run()
    # Nobody picked it up for minutes: the crawler service isn't running; asking again is allowed
    control = _stat(db, now=written + timedelta(minutes=5)).build()["control"]
    assert control["state"] == "not_picked_up" and control["can_run"]


def test_run_now_waits_for_the_cooldown_after_a_pass(db):
    stat = _stat(db, now=datetime(2026, 11, 26, 12, 10, tzinfo=timezone.utc))
    assert stat.build()["control"] == {"state": "cooldown", "can_run": False,
                                       "until": "2026-11-26T12:15:00+00:00"}
    with pytest.raises(CrawlerBusy, match="less than 15 minutes"):
        stat.request_run()
    assert not (db.parent / "run-now").exists()


def test_run_now_is_refused_while_a_pass_runs(db):
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO crawl_runs (started_at, status) VALUES ('2026-11-26T13:55:00+00:00', 'running')")
    conn.commit()
    conn.close()
    assert _stat(db).build()["control"]["state"] == "running"
    with pytest.raises(CrawlerBusy, match="already running"):
        _stat(db).request_run()


def test_the_trigger_is_reported_when_the_crawler_records_it(db):
    assert {r["trigger"] for r in _stat(db).build()["runs"]} == {"schedule"}   # older table: no column
    conn = sqlite3.connect(db)
    conn.execute("ALTER TABLE crawl_runs ADD COLUMN trigger TEXT NOT NULL DEFAULT 'schedule'")
    conn.execute("UPDATE crawl_runs SET trigger = 'request' WHERE id = 5")
    conn.commit()
    conn.close()
    assert _stat(db).build()["runs"][-1]["trigger"] == "request"


def test_api_run_needs_the_my_stats_header(db, monkeypatch):
    monkeypatch.setenv("PROPERTIES_DB", str(db))
    client = TestClient(app)
    assert client.post("/api/crawler/run").status_code == 403
    assert not (db.parent / "run-now").exists()
    r = client.post("/api/crawler/run", headers={"X-Requested-With": "my-stats"})
    assert r.status_code == 200 and r.json()["control"]["state"] == "requested"
    assert (db.parent / "run-now").exists()
    # Asked again straight away: refused, the first request is still waiting
    assert client.post("/api/crawler/run", headers={"X-Requested-With": "my-stats"}).status_code == 409
