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
import hmac
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware

from loopeng import observability
from loopeng.config import load

from . import services
from .api import router
from .engine import EngineController
from .events import bus

# Persisted provider keys (`.env.local`, written by PUT /api/providers/{id}/key)
# are loaded here so a restart keeps them live. Plain `.env` is intentionally
# NOT auto-loaded — `python -m webapp` (the dev entrypoint) handles that.
try:
    from dotenv import load_dotenv as _load_dotenv
    _load_dotenv(Path(__file__).resolve().parent.parent / ".env.local")
except Exception:  # noqa: BLE001 — optional dependency; never block startup
    pass

STATIC_DIR = Path(__file__).resolve().parent / "static"

# Unauthenticated by default — matches the zero-friction local-dev experience
# (`python -m webapp` on your own laptop needs no setup). Set WEB_AUTH_TOKEN
# before exposing this console beyond localhost: every /api/* call and the
# WebSocket feed then require `Authorization: Bearer <token>`. This is the
# console's only access control — nothing else gates delete/rerun/engine
# stop/GitHub-publishing endpoints, so treat the token as seriously as the
# GITHUB_TOKEN it can trigger.
_AUTH_TOKEN = os.environ.get("WEB_AUTH_TOKEN", "")


def _token_ok(conn) -> bool:
    """Check a bearer token on either an HTTP Request or a WebSocket.

    Accepts the token via the `Authorization: Bearer` header (HTTP clients,
    tests, curl) or a `?token=` query parameter (the browser WebSocket API
    cannot set custom headers on the handshake, so this is the only way an
    in-browser client can authenticate the live feed).
    """
    if not _AUTH_TOKEN:
        return True  # auth not configured — unchanged local-dev behavior
    header = conn.headers.get("authorization", "")
    prefix = "Bearer "
    candidate = header[len(prefix):] if header.startswith(prefix) else ""
    if not candidate:
        candidate = conn.query_params.get("token", "")
    # constant-time compare — a static credential must not leak via timing
    return bool(candidate) and hmac.compare_digest(candidate, _AUTH_TOKEN)


class _AuthMiddleware(BaseHTTPMiddleware):
    """Gate every /api/* request (the WebSocket is checked separately in
    api.py, since its handshake doesn't go through HTTP middleware the same
    way). Static files and /healthz stay open — they carry no capability."""

    async def dispatch(self, request: Request, call_next):
        if request.url.path.startswith("/api") and not _token_ok(request):
            return JSONResponse({"detail": "unauthorized"}, status_code=401)
        return await call_next(request)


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
    app.add_middleware(_AuthMiddleware)
    app.include_router(router)

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    # Live preview of a task's published output (item 2). Registered BEFORE the
    # catch-all static mount below, which would otherwise swallow this path.
    # Served from the console itself so the user can verify a deliverable
    # without hunting for the folder and running it by hand.
    @app.get("/preview/{task_id}/{rel:path}")
    def preview(task_id: str, rel: str):
        from fastapi.responses import Response
        try:
            found = services.preview_file(task_id, rel)
        except ValueError as exc:          # path traversal
            raise HTTPException(400, str(exc))
        if found is None:
            raise HTTPException(404, "not found")
        data, ctype = found
        # Sandboxed: model-authored HTML is untrusted, so it must not be able
        # to script against the console's own origin or be embedded elsewhere.
        return Response(content=data, media_type=ctype, headers={
            "X-Frame-Options": "SAMEORIGIN",
            "Content-Security-Policy": "sandbox allow-scripts allow-forms;",
        })

    if STATIC_DIR.exists():
        # index served explicitly so the root path returns the SPA shell.
        @app.get("/")
        def index():
            return FileResponse(STATIC_DIR / "index.html")

        app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")

    return app


app = create_app()
