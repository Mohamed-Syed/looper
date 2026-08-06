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
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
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

# ============================================================================
# Authentication.
#
# The console ships with a real sign-in page (username + password). It is ON
# by default: unless LOOPER_AUTH_DISABLED=1, every browser must sign in and
# every /api/* call must carry either a signed session cookie or a valid
# WEB_AUTH_TOKEN bearer (kept for programmatic clients/tests).
#
#   LOOPER_USERNAME   login username            (default "admin")
#   LOOPER_PASSWORD   login password; if unset, a random one is generated on
#                     first start and written to data/.admin-password
#   LOOPER_SECRET     HMAC secret for session cookies; if unset, a random
#                     one is generated and persisted to data/.session-secret
#   WEB_AUTH_TOKEN    optional bearer token, still accepted on /api/* and the
#                     WebSocket feed (Authorization: Bearer or ?token=)
#   LOOPER_AUTH_DISABLED=1   zero-friction local-dev mode: everything open
# ============================================================================
import base64  # noqa: E402
import secrets  # noqa: E402
import time  # noqa: E402

_AUTH_DISABLED = os.environ.get("LOOPER_AUTH_DISABLED", "") in ("1", "true", "yes", "on")
_AUTH_USERNAME = os.environ.get("LOOPER_USERNAME", "admin")
_AUTH_TOKEN = os.environ.get("WEB_AUTH_TOKEN", "")

_DATA_DIR = Path(os.environ.get("LOOP_HOME") or
                 Path(__file__).resolve().parent.parent) / "data"
_SESSION_TTL = 60 * 60 * 12          # 12 hours
_SESSION_COOKIE = "looper_session"


def _first_run_secret(name: str) -> bytes:
    """Persisted random secret (created once, reused across restarts)."""
    path = _DATA_DIR / name
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            raw = path.read_text(encoding="utf-8").strip()
            if raw:
                return raw.encode()
        val = secrets.token_bytes(32)
        path.write_text(base64.b64encode(val).decode(), encoding="utf-8")
        return val
    except Exception:  # noqa: BLE001 — never block startup over a secret file
        return secrets.token_bytes(32)  # volatile fallback: sessions reset on restart


def _resolve_password() -> str:
    """The login password. Env wins; otherwise a generated one persisted to
    data/.admin-password so the operator can read it after a hidden start."""
    env = os.environ.get("LOOPER_PASSWORD", "")
    if env:
        return env
    path = _DATA_DIR / ".admin-password"
    try:
        if path.exists():
            raw = path.read_text(encoding="utf-8").strip()
            for line in raw.splitlines():
                if line.startswith("password: "):
                    return line[len("password: "):]
        pw = secrets.token_urlsafe(12)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            f"Looper console sign-in\n"
            f"username: {_AUTH_USERNAME}\n"
            f"password: {pw}\n\n"
            f"Change it by setting LOOPER_USERNAME / LOOPER_PASSWORD "
            f"in .env and restarting.\n",
            encoding="utf-8")
        return pw
    except Exception:  # noqa: BLE001 — fall back to a volatile generated one
        return secrets.token_urlsafe(12)


_AUTH_PASSWORD = _resolve_password()
_SESSION_SECRET = _first_run_secret(".session-secret")


def _sign_session(username: str) -> str:
    exp = int(time.time()) + _SESSION_TTL
    payload = f"{username}|{exp}"
    sig = hmac.new(_SESSION_SECRET, payload.encode(), "sha256").hexdigest()
    return f"{payload}|{sig}"


def _session_user(cookies) -> str | None:
    """Return the signed-in username from the session cookie, or None."""
    raw = (cookies or {}).get(_SESSION_COOKIE, "")
    if not raw:
        return None
    try:
        username, exp, sig = raw.rsplit("|", 2)
        expect = hmac.new(_SESSION_SECRET, f"{username}|{exp}".encode(),
                          "sha256").hexdigest()
        if not hmac.compare_digest(sig, expect):
            return None
        if int(exp) < time.time():
            return None
        return username
    except Exception:  # noqa: BLE001 — malformed cookie = not signed in
        return None


def _token_ok(conn) -> bool:
    """Check a bearer token on either an HTTP Request or a WebSocket.

    Accepts the token via the `Authorization: Bearer <t>` header (HTTP
    clients, tests, curl) or a `?token=` query parameter (the browser
    WebSocket API cannot set custom headers on the handshake, so this is the
    only way an in-browser client can authenticate the live feed).
    """
    if not _AUTH_TOKEN:
        return True  # no bearer token configured — the cookie/session path decides
    header = conn.headers.get("authorization", "")
    prefix = "Bearer "
    candidate = header[len(prefix):] if header.startswith(prefix) else ""
    if not candidate:
        candidate = conn.query_params.get("token", "")
    # constant-time compare — a static credential must not leak via timing
    return bool(candidate) and hmac.compare_digest(candidate, _AUTH_TOKEN)


def _authed(conn) -> str | None:
    """Authenticated username, or None. Session cookie or bearer token."""
    if _AUTH_DISABLED:
        return "local"
    user = _session_user(getattr(conn, "cookies", None))
    if user:
        return user
    # bearer token only counts when one is actually configured — _token_ok
    # returns True for an unset token under the old opt-in semantics, which
    # must NOT open the gate in password mode.
    if _AUTH_TOKEN and _token_ok(conn):
        return "local"
    return None


class _AuthMiddleware(BaseHTTPMiddleware):
    """Gate the console behind the sign-in page.

    Open: /healthz, /login, static assets (no capability) and /api/auth/*.
    Gated: every other path. /api/* answers 401 so programmatic clients can
    react; browser pages bounce to /login. The WebSocket feed is checked
    separately in api.py (its handshake bypasses HTTP middleware).
    """

    _OPEN_PREFIXES = ("/healthz", "/login", "/styles.css", "/app.js",
                      "/vis-network.min.js", "/apexcharts.min.js",
                      "/favicon.ico", "/api/auth/")

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if _AUTH_DISABLED or path.startswith(self._OPEN_PREFIXES):
            return await call_next(request)
        if _authed(request):
            return await call_next(request)
        if path.startswith("/api"):
            return JSONResponse({"detail": "unauthorized"}, status_code=401)
        return RedirectResponse("/login", status_code=302)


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

        # the sign-in page — the front of the console when auth is on
        @app.get("/login")
        def login_page():
            return FileResponse(STATIC_DIR / "login.html")

        app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")

    return app


app = create_app()
