"""Server assembly — FastAPI app factory for the Looper web console.

Wires the API router, static SPA, the in-process engine controller, and the
live event bus. Run it with:

    python -m webapp                      # dev server on http://localhost:8080
    uvicorn webapp.server:app             # or via uvicorn directly

Config comes from the same loopeng config/ tree the CLI uses, so the web
console and the CLI operate on one shared queue and state.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from loopeng import observability
from loopeng.config import load

from .api import router
from .engine import EngineController
from .events import bus

STATIC_DIR = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg = load()
    cfg.paths.ensure()
    observability.setup(cfg.paths.logs)
    bus.attach(asyncio.get_running_loop())
    app.state.engine = EngineController()
    observability.trace("web.server.start")
    try:
        yield
    finally:
        await app.state.engine.shutdown()
        bus.detach()
        observability.trace("web.server.stop")


def create_app() -> FastAPI:
    app = FastAPI(
        title="Looper Web Console",
        description="Web control plane for the Looper autonomous coding platform.",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.include_router(router)

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    if STATIC_DIR.exists():
        # index served explicitly so the root path returns the SPA shell.
        @app.get("/")
        def index():
            return FileResponse(STATIC_DIR / "index.html")

        app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")

    return app


app = create_app()
