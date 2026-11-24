"""Expenses recorded by the uk-agents expenditure tracker.

Reads the tracker's SQLite ledger (``expenses.db``) strictly read-only. Schema
(owned by uk-agents ``agents/expenditure/ledger.py``):

    expenses(id, spent_on 'YYYY-MM-DD', month 'YYYY-MM', place, amount_cents,
             created_at, deleted_at)       -- undo sets deleted_at; rows never removed
"""

import os
import sqlite3
from datetime import date
from pathlib import Path

from .base import Stat, StatUnavailable

DEFAULT_DB = Path.home() / ".local/share/uk-agents/expenses/expenses.db"
MONTHS_SHOWN = 12
TOP_PLACES = 10


def _db_path() -> Path:
    return Path(os.environ.get("EXPENSES_DB", DEFAULT_DB)).expanduser()


def _last_months(today: date, n: int) -> list[str]:
    """['YYYY-MM', ...] for the n months ending with today's month, oldest first."""
    y, m = today.year, today.month
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return out[::-1]


def _month_label(ym: str) -> str:
    y, m = map(int, ym.split("-"))
    return date(y, m, 1).strftime("%b %Y")


class ExpensesStat(Stat):
    id = "expenses"
    title = "Expenses"
    description = "Spending logged through the uk-agents Expenditure Tracker"

    def __init__(self, db_path: Path | None = None, today: date | None = None):
        self._db_path = db_path
        self._today = today

    def _connect(self) -> sqlite3.Connection:
        path = self._db_path or _db_path()
        if not path.exists():
            raise StatUnavailable(f"Expense ledger not found at {path}")
        # mode=ro: never write to the tracker's database
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def build(self) -> dict:
        today = self._today or date.today()
        months = _last_months(today, MONTHS_SHOWN)
        this_month, last_month = months[-1], months[-2]

        try:
            with self._connect() as conn:
                per_month = {
                    r["month"]: (r["cents"], r["n"])
                    for r in conn.execute(
                        "SELECT month, SUM(amount_cents) AS cents, COUNT(*) AS n "
                        "FROM expenses WHERE deleted_at IS NULL AND month >= ? "
                        "GROUP BY month",
                        (months[0],),
                    )
                }
                places = conn.execute(
                    "SELECT place, SUM(amount_cents) AS cents FROM expenses "
                    "WHERE deleted_at IS NULL AND month = ? "
                    "GROUP BY place ORDER BY cents DESC",
                    (this_month,),
                ).fetchall()
                latest = conn.execute(
                    "SELECT spent_on FROM expenses WHERE deleted_at IS NULL "
                    "ORDER BY spent_on DESC, id DESC LIMIT 1"
                ).fetchone()
        except sqlite3.Error as e:
            raise StatUnavailable(f"Could not read the expense ledger: {e}") from e

        def eur(month: str) -> float:
            return per_month.get(month, (0, 0))[0] / 100

        place_points = [{"label": r["place"], "value": r["cents"] / 100} for r in places]
        if len(place_points) > TOP_PLACES:
            rest = sum(p["value"] for p in place_points[TOP_PLACES - 1:])
            place_points = place_points[: TOP_PLACES - 1] + [{"label": "Other", "value": rest}]

        return {
            "tiles": [
                {"label": f"This month · {_month_label(this_month)}",
                 "value": eur(this_month), "format": "eur",
                 "note": f"{per_month.get(this_month, (0, 0))[1]} expenses"},
                {"label": f"Last month · {_month_label(last_month)}",
                 "value": eur(last_month), "format": "eur",
                 "note": f"{per_month.get(last_month, (0, 0))[1]} expenses"},
                {"label": f"{MONTHS_SHOWN}-month total",
                 "value": sum(eur(m) for m in months), "format": "eur",
                 "note": None},
            ],
            "charts": [
                {"kind": "bar", "title": "Spending per month", "format": "eur",
                 "points": [{"label": _month_label(m), "value": eur(m)} for m in months],
                 "empty": None},
                {"kind": "hbar", "title": f"Where it went · {_month_label(this_month)}",
                 "format": "eur", "points": place_points,
                 "empty": "No expenses this month yet."},
            ],
            "note": f"Last expense on {latest['spent_on']}" if latest else "No expenses recorded yet",
        }
