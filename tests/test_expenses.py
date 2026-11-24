import sqlite3
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.stats.base import StatUnavailable
from app.stats.expenses import ExpensesStat, _last_months

SCHEMA = """
CREATE TABLE expenses (
    id INTEGER PRIMARY KEY AUTOINCREMENT, spent_on TEXT NOT NULL, month TEXT NOT NULL,
    place TEXT NOT NULL, amount_cents INTEGER NOT NULL, created_at TEXT NOT NULL, deleted_at TEXT
);
"""


@pytest.fixture
def ledger(tmp_path):
    path = tmp_path / "expenses.db"
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    rows = [
        ("2026-11-24", "Colruyt", 3000, None),
        ("2026-11-24", "Aldi", 2000, None),
        ("2026-11-20", "Colruyt", 1000, None),
        ("2026-11-21", "IKEA", 9900, "2026-11-21 10:00:00"),  # undone → ignored
        ("2026-10-02", "Aldi", 1550, None),
        ("2025-10-02", "Old", 500, None),  # outside the 12-month window
    ]
    conn.executemany(
        "INSERT INTO expenses (spent_on, month, place, amount_cents, created_at, deleted_at) "
        "VALUES (?, substr(?, 1, 7), ?, ?, '2026-01-01', ?)",
        [(d, d, p, c, x) for d, p, c, x in rows],
    )
    conn.commit()
    conn.close()
    return path


def test_last_months_crosses_year():
    assert _last_months(date(2026, 2, 5), 3) == ["2025-12", "2026-01", "2026-02"]


def test_build(ledger):
    out = ExpensesStat(ledger, today=date(2026, 11, 24)).build()
    tiles = {t["label"].split(" · ")[0]: t for t in out["tiles"]}
    assert tiles["This month"]["value"] == 60.0
    assert tiles["This month"]["note"] == "3 expenses"
    assert tiles["Last month"]["value"] == 15.5
    assert tiles["12-month total"]["value"] == 75.5

    monthly, places = out["charts"]
    assert len(monthly["points"]) == 12
    assert monthly["points"][0]["label"] == "Dec 2025"
    assert monthly["points"][-1] == {"label": "Nov 2026", "value": 60.0}
    assert places["points"] == [{"label": "Colruyt", "value": 40.0}, {"label": "Aldi", "value": 20.0}]
    assert out["note"] == "Last expense on 2026-11-24"


def test_missing_db(tmp_path):
    with pytest.raises(StatUnavailable):
        ExpensesStat(tmp_path / "nope.db").build()


def test_api(ledger, monkeypatch):
    monkeypatch.setenv("EXPENSES_DB", str(ledger))
    c = TestClient(app)
    assert c.get("/api/stats").json()[0]["id"] == "expenses"
    d = c.get("/api/stats/expenses").json()
    assert d["ok"] and len(d["charts"]) == 2
    assert c.get("/api/stats/nope").status_code == 404
    assert "my-stats" in c.get("/").text


def test_api_reports_missing_db(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPENSES_DB", str(tmp_path / "nope.db"))
    d = TestClient(app).get("/api/stats/expenses").json()
    assert d["ok"] is False and "not found" in d["error"]
