"""Property listings found by the uk-agents property crawler.

Reads the crawler's SQLite database (``seen.db``) strictly read-only. The
``listings`` table is owned by uk-agents ``property_crawler/seen_store.py`` (see its
README, "The listings table"):

    listings(id, site, url, content_hash, first_seen, last_seen,        -- ISO 8601 UTC
             title, description, city, postcode, price, price_text, currency,
             rooms, area, property_type, deal 'rent'|'sale', availability, photo,
             extra JSON, updated_at)

Rows written before the crawler stored details have ``availability`` NULL; they are
left out until the crawler sees them again.
"""

import json
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .base import Stat, StatUnavailable

DEFAULT_DB = Path.home() / ".local/share/property-crawler/seen.db"
NEEDED_COLUMNS = {"title", "city", "price", "deal", "availability", "property_type", "first_seen"}
HAS_DETAILS = "availability IS NOT NULL"
MAX_LIMIT = 200
TOP_CITIES = 200

SORTS = {
    "newest": "first_seen DESC, id",
    "oldest": "first_seen ASC, id",
    "price_asc": "price IS NULL, price ASC, first_seen DESC",
    "price_desc": "price IS NULL, price DESC, first_seen DESC",
    "area_desc": "area IS NULL, area DESC, first_seen DESC",
}

ITEM_COLUMNS = ("id, site, url, title, city, postcode, price, price_text, currency, rooms, area, "
                "property_type, deal, availability, photo, extra, first_seen, last_seen, updated_at")


def _db_path() -> Path:
    return Path(os.environ.get("PROPERTIES_DB", DEFAULT_DB)).expanduser()


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Filters:
    deal: str | None = None            # rent | sale
    city: str | None = None
    property_type: str | None = None
    availability: str | None = None
    site: str | None = None
    q: str | None = None               # words in title, city, postcode or description
    min_price: float | None = None
    max_price: float | None = None
    min_rooms: float | None = None
    min_area: float | None = None
    since_days: int | None = None      # first seen within the last N days

    def where(self, now: datetime) -> tuple[str, list]:
        clauses, args = [HAS_DETAILS], []
        for column, value in (("deal", self.deal), ("city", self.city), ("property_type", self.property_type),
                              ("availability", self.availability), ("site", self.site)):
            if value:
                clauses.append(f"{column} = ? COLLATE NOCASE")
                args.append(value)
        for column, op, value in (("price", ">=", self.min_price), ("price", "<=", self.max_price),
                                  ("rooms", ">=", self.min_rooms), ("area", ">=", self.min_area)):
            if value is not None:
                clauses.append(f"{column} {op} ?")
                args.append(value)
        if self.since_days:
            clauses.append("first_seen >= ?")
            args.append(_iso(now - timedelta(days=self.since_days)))
        for word in (self.q or "").split()[:8]:
            clauses.append("(title LIKE ? OR city LIKE ? OR postcode LIKE ? OR description LIKE ?)")
            args.extend([f"%{word}%"] * 4)
        return " AND ".join(clauses), args


class PropertiesStat(Stat):
    id = "properties"
    title = "Properties"
    description = "Listings found by the uk-agents property crawler, newest first"

    def __init__(self, db_path: Path | None = None, now: datetime | None = None):
        self._db_path = db_path
        self._now = now

    def _clock(self) -> datetime:
        return self._now or datetime.now(timezone.utc)

    def _connect(self) -> sqlite3.Connection:
        path = self._db_path or _db_path()
        if not path.exists():
            raise StatUnavailable(f"Property crawler database not found at {path}")
        # mode=ro: never write to the crawler's database
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            columns = {r["name"] for r in conn.execute("PRAGMA table_info(listings)")}
        except sqlite3.Error as e:
            conn.close()
            raise StatUnavailable(f"Could not read the property crawler database: {e}") from e
        if not NEEDED_COLUMNS <= columns:
            conn.close()
            raise StatUnavailable("The property crawler doesn't store listing details yet — "
                                  "update uk-agents and let the crawler run once.")
        return conn

    # --- dashboard section ---------------------------------------------------

    def build(self) -> dict:
        week_ago = _iso(self._clock() - timedelta(days=7))
        try:
            with self._connect() as conn:
                row = conn.execute(
                    f"""SELECT COUNT(*) AS total,
                               SUM(first_seen >= ?) AS new_week,
                               SUM(deal = 'rent') AS rent,
                               SUM(deal = 'sale') AS sale,
                               SUM(availability = 'available') AS available,
                               MAX(last_seen) AS last_seen
                        FROM listings WHERE {HAS_DETAILS}""",
                    (week_ago,),
                ).fetchone()
        except sqlite3.Error as e:
            raise StatUnavailable(f"Could not read the property crawler database: {e}") from e
        total = row["total"] or 0
        return {
            "view": "properties",       # the page shows the listing browser under the tiles
            "tiles": [
                {"label": "New this week", "value": row["new_week"] or 0, "format": "int",
                 "note": f"of {total} listings"},
                {"label": "For rent", "value": row["rent"] or 0, "format": "int", "note": None},
                {"label": "For sale", "value": row["sale"] or 0, "format": "int", "note": None},
                {"label": "Available", "value": row["available"] or 0, "format": "int",
                 "note": "not under offer, sold or rented"},
            ],
            "charts": [],
            "note": f"Crawler last saw listings at {row['last_seen'][:16].replace('T', ' ')} UTC"
                    if row["last_seen"] else "The crawler hasn't stored any listings yet",
        }

    # --- listing browser -----------------------------------------------------

    def search(self, filters: Filters, sort: str = "newest", limit: int = 48, offset: int = 0) -> dict:
        """One page of matching listings, the total, and the values each filter can take."""
        order = SORTS.get(sort, SORTS["newest"])
        limit = max(1, min(int(limit), MAX_LIMIT))
        offset = max(0, int(offset))
        now = self._clock()
        where, args = filters.where(now)
        try:
            with self._connect() as conn:
                total = conn.execute(f"SELECT COUNT(*) FROM listings WHERE {where}", args).fetchone()[0]
                rows = conn.execute(
                    f"SELECT {ITEM_COLUMNS} FROM listings WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?",
                    [*args, limit, offset],
                ).fetchall()
                facets = self._facets(conn)
        except sqlite3.Error as e:
            raise StatUnavailable(f"Could not read the property crawler database: {e}") from e
        return {
            "total": total,
            "offset": offset,
            "items": [self._item(r) for r in rows],
            "facets": facets,
            "now": _iso(now),
        }

    @staticmethod
    def _facets(conn: sqlite3.Connection) -> dict:
        def counts(column: str, limit: int | None = None) -> list[dict]:
            sql = (f"SELECT {column} AS value, COUNT(*) AS n FROM listings "
                   f"WHERE {HAS_DETAILS} AND {column} IS NOT NULL AND {column} != '' "
                   f"GROUP BY {column} COLLATE NOCASE ORDER BY n DESC, value")
            if limit:
                sql += f" LIMIT {int(limit)}"
            return [{"value": r["value"], "count": r["n"]} for r in conn.execute(sql)]

        return {
            "deal": counts("deal"),
            "city": counts("city", TOP_CITIES),
            "property_type": counts("property_type"),
            "availability": counts("availability"),
            "site": counts("site"),
        }

    @staticmethod
    def _item(r: sqlite3.Row) -> dict:
        item = dict(r)
        try:
            item["extra"] = json.loads(r["extra"]) if r["extra"] else {}
        except ValueError:
            item["extra"] = {}
        return item
