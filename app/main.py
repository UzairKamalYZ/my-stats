"""my-stats: a personal dashboard. Each section comes from a module in app/stats/."""

import logging
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .stats import REGISTRY
from .stats.base import StatUnavailable

log = logging.getLogger("my-stats")
STATIC = Path(__file__).parent / "static"
_BY_ID = {s.id: s for s in REGISTRY}

app = FastAPI(title="my-stats")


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


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True}


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
