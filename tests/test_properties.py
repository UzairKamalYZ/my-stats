import json
import sqlite3
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.stats.base import StatUnavailable
from app.stats.properties import Filters, PropertiesStat

NOW = datetime(2026, 11, 25, 12, 0, tzinfo=timezone.utc)

# As uk-agents property_crawler/seen_store.py creates it (the old table plus the detail columns)
SCHEMA = """
CREATE TABLE listings (
    id TEXT PRIMARY KEY, site TEXT NOT NULL, url TEXT NOT NULL, content_hash TEXT NOT NULL,
    first_seen TEXT NOT NULL, last_seen TEXT NOT NULL,
    title TEXT, description TEXT, city TEXT, postcode TEXT, price REAL, price_text TEXT, currency TEXT,
    rooms REAL, area REAL, property_type TEXT, deal TEXT, availability TEXT, photo TEXT, extra TEXT,
    updated_at TEXT
);
"""

ROWS = [
    # id, site, first_seen, title, city, postcode, price, rooms, area, type, deal, availability
    ("a", "immoweb", "2026-11-25T09:00:00+00:00", "Bright flat", "Ghent", "9000", 1150, 2, 70, "Apartment", "rent", "available"),
    ("b", "immoweb", "2026-11-24T09:00:00+00:00", "Family house", "Leuven", "3000", 495000, 4, 180, "House", "sale", "under offer"),
    ("c", "zimmo", "2026-11-10T09:00:00+00:00", "Studio near station", "Ghent", "9000", 650, 0, 28, "Studio", "rent", "rented"),
    ("d", "immoweb", "2026-11-20T09:00:00+00:00", "Penthouse", "Brussels", "1000", None, 3, 140, "Penthouse", "sale", "available"),
]


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "seen.db"
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    for i, site, seen, title, city, pc, price, rooms, area, kind, deal, avail in ROWS:
        conn.execute(
            "INSERT INTO listings VALUES (?, ?, ?, 'h', ?, ?, ?, 'desc ' || ?, ?, ?, ?, NULL, 'EUR', ?, ?, ?, ?, ?, "
            "?, ?, ?)",
            (f"crawl-{i}", site, f"https://{site}.example/{i}", seen, seen, title, title, city, pc, price,
             rooms, area, kind, deal, avail, f"https://{site}.example/{i}.jpg", json.dumps({"floor": "2"}), seen),
        )
    # A row from before the crawler stored details: left out
    conn.execute("INSERT INTO listings (id, site, url, content_hash, first_seen, last_seen) "
                 "VALUES ('crawl-old', 'immoweb', 'u', 'h', '2026-11-25T11:00:00+00:00', '2026-11-25T11:00:00+00:00')")
    conn.commit()
    conn.close()
    return path


def _ids(result) -> list[str]:
    return [item["id"][len("crawl-"):] for item in result["items"]]


def test_newest_first_and_old_rows_without_details_are_left_out(db):
    out = PropertiesStat(db, now=NOW).search(Filters())
    assert _ids(out) == ["a", "b", "d", "c"]
    assert out["total"] == 4
    assert out["items"][0]["extra"] == {"floor": "2"}


@pytest.mark.parametrize("filters, expected", [
    (Filters(deal="rent"), ["a", "c"]),
    (Filters(deal="sale"), ["b", "d"]),
    (Filters(city="ghent"), ["a", "c"]),                  # case doesn't matter
    (Filters(property_type="House"), ["b"]),
    (Filters(availability="available"), ["a", "d"]),
    (Filters(site="zimmo"), ["c"]),
    (Filters(min_price=600, max_price=2000), ["a", "c"]),  # no price → left out of a price filter
    (Filters(min_rooms=3), ["b", "d"]),
    (Filters(min_area=100), ["b", "d"]),
    (Filters(since_days=7), ["a", "b", "d"]),
    (Filters(q="station ghent"), ["c"]),                  # every word must match
    (Filters(q="9000"), ["a", "c"]),
    (Filters(deal="rent", availability="available", city="Ghent"), ["a"]),
])
def test_filters(db, filters, expected):
    assert _ids(PropertiesStat(db, now=NOW).search(filters)) == expected


@pytest.mark.parametrize("sort, expected", [
    ("oldest", ["c", "d", "b", "a"]),
    ("price_asc", ["c", "a", "b", "d"]),                  # unknown price last
    ("price_desc", ["b", "a", "c", "d"]),
    ("area_desc", ["b", "d", "a", "c"]),
    ("nonsense", ["a", "b", "d", "c"]),
])
def test_sorts(db, sort, expected):
    assert _ids(PropertiesStat(db, now=NOW).search(Filters(), sort=sort)) == expected


def test_paging_and_facets(db):
    stat = PropertiesStat(db, now=NOW)
    first, second = stat.search(Filters(), limit=3), stat.search(Filters(), limit=3, offset=3)
    assert (_ids(first), _ids(second), second["total"]) == (["a", "b", "d"], ["c"], 4)
    facets = first["facets"]
    assert facets["deal"] == [{"value": "rent", "count": 2}, {"value": "sale", "count": 2}]
    assert facets["city"][0] == {"value": "Ghent", "count": 2}
    assert {f["value"] for f in facets["availability"]} == {"available", "under offer", "rented"}
    assert facets["site"] == [{"value": "immoweb", "count": 3}, {"value": "zimmo", "count": 1}]


def test_build_tiles(db):
    out = PropertiesStat(db, now=NOW).build()
    assert out["view"] == "properties"
    tiles = {t["label"]: t for t in out["tiles"]}
    assert tiles["New this week"]["value"] == 3 and tiles["New this week"]["note"] == "of 4 listings"
    assert (tiles["For rent"]["value"], tiles["For sale"]["value"], tiles["Available"]["value"]) == (2, 2, 2)
    assert out["note"] == "Crawler last saw listings at 2026-11-25 09:00 UTC"


def test_database_is_opened_read_only(db):
    stat = PropertiesStat(db, now=NOW)
    with pytest.raises(sqlite3.OperationalError):
        with stat._connect() as conn:
            conn.execute("DELETE FROM listings")


def test_missing_db(tmp_path):
    with pytest.raises(StatUnavailable, match="not found"):
        PropertiesStat(tmp_path / "nope.db").build()


def test_old_crawler_database_without_details(tmp_path):
    path = tmp_path / "seen.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE listings (id TEXT PRIMARY KEY, site TEXT, url TEXT, content_hash TEXT, "
                 "first_seen TEXT, last_seen TEXT)")
    conn.close()
    with pytest.raises(StatUnavailable, match="update uk-agents"):
        PropertiesStat(path).search(Filters())


def test_api(db, monkeypatch):
    monkeypatch.setenv("PROPERTIES_DB", str(db))
    c = TestClient(app)
    assert "properties" in [s["id"] for s in c.get("/api/stats").json()]
    stat = c.get("/api/stats/properties").json()
    assert stat["ok"] and stat["view"] == "properties"
    d = c.get("/api/properties", params={"deal": "rent", "city": "Ghent", "sort": "price_asc"}).json()
    assert d["ok"] and [i["title"] for i in d["items"]] == ["Studio near station", "Bright flat"]
    assert c.get("/api/properties", params={"deal": "swap"}).status_code == 422
    assert c.get("/api/properties", params={"limit": 1000}).status_code == 422


def test_api_reports_missing_db(tmp_path, monkeypatch):
    monkeypatch.setenv("PROPERTIES_DB", str(tmp_path / "nope.db"))
    c = TestClient(app)
    assert c.get("/api/properties").json() == {"ok": False, "error": f"Property crawler database not found at {tmp_path / 'nope.db'}"}
    assert c.get("/api/stats/properties").json()["ok"] is False
