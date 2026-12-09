"""my-stats: a personal dashboard. Each section comes from a module in app/stats/."""

import logging
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .stats import REGISTRY
from .stats.base import StatUnavailable
from .stats.crawler import CrawlerBusy, CrawlerStat
from .stats.properties import SORTS, Filters, PropertiesStat

log = logging.getLogger("my-stats")
STATIC = Path(__file__).parent / "static"
_BY_ID = {s.id: s for s in REGISTRY}

app = FastAPI(title="mini-me")


@app.get("/api/stats")
def list_stats() -> list[dict]:
    return [s.meta() for s in REGISTRY]


@app.get("/api/stats/{stat_id}")
def get_stat(stat_id: str) -> dict:
    stat = _BY_ID.get(stat_id)
    if stat is None:
        raise HTTPException(404, f"Unknown stat {stat_id!r}")
    try:
        return {**stat.meta(), "ok": True, **stat.build()}
    except StatUnavailable as e:
        return {**stat.meta(), "ok": False, "error": str(e)}
    except Exception:
        log.exception("stat %s failed", stat_id)
        return {**stat.meta(), "ok": False, "error": "This section failed to load (see server log)."}


@app.get("/api/properties")
def search_properties(
    deal: str | None = Query(None, pattern="^(rent|sale)$"),
    city: str | None = None,
    type: str | None = None,
    availability: str | None = None,
    site: str | None = None,
    q: str | None = Query(None, max_length=200),
    min_price: float | None = Query(None, ge=0),
    max_price: float | None = Query(None, ge=0),
    min_rooms: float | None = Query(None, ge=0),
    min_area: float | None = Query(None, ge=0),
    since_days: int | None = Query(None, ge=1, le=3650),
    sort: str = Query("newest", pattern="^(" + "|".join(SORTS) + ")$"),
    limit: int = Query(48, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict:
    """Crawled listings, filtered; newest first unless sort says otherwise."""
    stat = _BY_ID["properties"]
    assert isinstance(stat, PropertiesStat)
    filters = Filters(deal=deal, city=city, property_type=type, availability=availability, site=site, q=q,
                      min_price=min_price, max_price=max_price, min_rooms=min_rooms, min_area=min_area,
                      since_days=since_days)
    try:
        return {"ok": True, **stat.search(filters, sort=sort, limit=limit, offset=offset)}
    except StatUnavailable as e:
        return {"ok": False, "error": str(e)}


@app.post("/api/crawler/run")
def run_crawler(x_requested_with: str | None = Header(None)) -> dict:
    """Ask the property crawler to start a pass now ("Run crawler now" on the Crawler page)."""
    # A custom header: another site can't send it without a CORS preflight, which this app
    # never answers, so a link or form elsewhere can't start the crawler
    if x_requested_with != "my-stats":
        raise HTTPException(403, "Missing X-Requested-With: my-stats")
    stat = _BY_ID["crawler"]
    assert isinstance(stat, CrawlerStat)
    try:
        return {"ok": True, "control": stat.request_run()}
    except CrawlerBusy as e:
        raise HTTPException(409, str(e))
    except StatUnavailable as e:
        raise HTTPException(503, str(e))


@app.post("/api/stats/{stat_id}/run")
def run_stat_crawler(stat_id: str, x_requested_with: str | None = Header(None)) -> dict:
    """"Run crawler now" for any crawler section (property crawler, Colruyt prices)."""
    if x_requested_with != "my-stats":
        raise HTTPException(403, "Missing X-Requested-With: my-stats")
    stat = _BY_ID.get(stat_id)
    if not isinstance(stat, CrawlerStat):
        raise HTTPException(404, f"{stat_id!r} is not a crawler")
    try:
        return {"ok": True, "control": stat.request_run()}
    except CrawlerBusy as e:
        raise HTTPException(409, str(e))
    except StatUnavailable as e:
        raise HTTPException(503, str(e))


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True}


@app.get("/")
def index() -> FileResponse:
    # no-cache: the browser revalidates (ETag → 304) every load, so a deploy shows up at once
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


# Home-screen app ("Add to Home Screen"): manifest and icons live at the site root, where
# browsers and iOS look for them. Files are in static/pwa/.
PWA = STATIC / "pwa"
_ROOT_FILES = {
    "manifest.json": "application/manifest+json",
    "apple-touch-icon.png": "image/png",
    "icon-192.png": "image/png",
    "icon-512.png": "image/png",
    "icon-maskable-512.png": "image/png",
    "favicon.ico": "image/x-icon",
}
_ALIASES = {"apple-touch-icon-precomposed.png": "apple-touch-icon.png"}  # older iOS asks for this


def _root_file(name: str):
    """An endpoint with no parameters that serves one fixed file."""
    def endpoint() -> FileResponse:
        return FileResponse(PWA / name, media_type=_ROOT_FILES[name],
                            headers={"Cache-Control": "public, max-age=86400"})
    return endpoint


for _route, _file in {**{n: n for n in _ROOT_FILES}, **_ALIASES}.items():
    app.add_api_route(f"/{_route}", _root_file(_file), methods=["GET", "HEAD"], include_in_schema=False)


app.mount("/static", StaticFiles(directory=STATIC), name="static")
