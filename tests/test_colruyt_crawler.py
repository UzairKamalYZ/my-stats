"""The Colruyt price crawler (colruyt-intel) shown like the property crawler, with its own Run now."""
import json
import sqlite3
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.stats.colruyt import ColruytCrawlerStat
from app.stats.crawler import CrawlerBusy

NOW = datetime(2026, 12, 9, 14, 0, tzinfo=timezone.utc)

# As colruyt-intel colruyt_intel/db/schema.py creates them (the uk-agents contract plus extra columns)
SCHEMA = """
CREATE TABLE crawl_runs (id INTEGER PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL,
                         error TEXT, trigger TEXT NOT NULL DEFAULT 'schedule', products_ok INTEGER NOT NULL DEFAULT 0,
                         products_failed INTEGER NOT NULL DEFAULT 0, blocked INTEGER NOT NULL DEFAULT 0);
CREATE TABLE crawl_run_sites (run_id INTEGER NOT NULL, site TEXT NOT NULL, status TEXT NOT NULL,
                              pages INTEGER NOT NULL DEFAULT 0, found INTEGER NOT NULL DEFAULT 0,
                              new INTEGER NOT NULL DEFAULT 0, indexed INTEGER NOT NULL DEFAULT 0, detail TEXT,
                              PRIMARY KEY (run_id, site));
"""


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "colruyt-intel" / "colruyt.db"
    path.parent.mkdir()
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO crawl_runs (id, started_at, finished_at, status, trigger) VALUES "
                 "(1, '2026-12-09T02:00:00+00:00', '2026-12-09T02:03:30+00:00', 'ok', 'schedule')")
    conn.execute("INSERT INTO crawl_run_sites VALUES (1, 'colruyt-474', 'ok', 6, 135, 4, 135, NULL)")
    conn.commit()
    conn.close()
    return path


def test_reads_the_colruyt_database_with_price_wording(db):
    d = ColruytCrawlerStat(db, now=NOW).build()
    assert d["view"] == "crawler"
    assert [r["found"] for r in d["runs"]] == [135]
    labels = [t["label"] for t in d["tiles"]]
    assert "Prices last pass" in labels and "Price changes · 7 days" in labels


def test_run_now_writes_run_now_next_to_the_colruyt_database(db):
    now = datetime.now(timezone.utc)           # the request file gets the real mtime
    stat = ColruytCrawlerStat(db, now=now)
    assert stat.build()["control"] == {"state": "idle", "can_run": True}
    stat.request_run()
    assert json.loads((db.parent / "run-now").read_text())["by"] == "my-stats"
    with pytest.raises(CrawlerBusy):
        ColruytCrawlerStat(db, now=now).request_run()     # still waiting to be picked up


def test_default_database_path_and_env_override(monkeypatch, tmp_path):
    monkeypatch.delenv("COLRUYT_DB", raising=False)
    assert str(ColruytCrawlerStat()._db()).endswith(".local/share/colruyt-intel/colruyt.db")
    monkeypatch.setenv("COLRUYT_DB", str(tmp_path / "x.db"))
    assert ColruytCrawlerStat()._db() == tmp_path / "x.db"


def test_missing_database_says_colruyt(tmp_path):
    from app.stats.base import StatUnavailable
    with pytest.raises(StatUnavailable, match="Colruyt"):
        ColruytCrawlerStat(tmp_path / "nope.db", now=NOW).build()


def test_api_lists_it_and_runs_it_by_id(db, monkeypatch):
    monkeypatch.setenv("COLRUYT_DB", str(db))
    client = TestClient(app)
    assert any(s["id"] == "colruyt-crawler" for s in client.get("/api/stats").json())
    assert client.get("/api/stats/colruyt-crawler").json()["ok"]
    assert client.post("/api/stats/colruyt-crawler/run").status_code == 403
    r = client.post("/api/stats/colruyt-crawler/run", headers={"X-Requested-With": "my-stats"})
    assert r.status_code == 200 and r.json()["control"]["state"] == "requested"
    assert (db.parent / "run-now").exists()
    assert client.post("/api/stats/expenses/run", headers={"X-Requested-With": "my-stats"}).status_code == 404


def test_chart_title_speaks_of_prices(db):
    assert ColruytCrawlerStat(db, now=NOW).build()["chart_title"] == "Prices found per pass"
