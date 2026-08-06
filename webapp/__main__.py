"""`python -m webapp` — start the web console with a bundled dev server."""

from __future__ import annotations

import logging
import os

# Load local secrets from .env (git-ignored) into the environment BEFORE any
# loopeng/config reads os.environ. Safe no-op if python-dotenv is absent or the
# file is missing.
try:
    from dotenv import load_dotenv
    load_dotenv()  # reads ./.env by default
except Exception:  # noqa: BLE001
    pass


class _WebsocketNoiseFilter(logging.Filter):
    """Silence uvicorn's benign WebSocket-disconnect log noise on Windows.

    When a browser tab with a live feed WebSocket disconnects mid-send, uvicorn's
    Windows proactor loop logs `socket.send() raised exception.` plus a
    `ConnectionResetError: [WinError 10054]` traceback. This is cosmetic — the
    app-level handler already catches WebSocketDisconnect and keeps serving — but
    it spams the console if several tabs/devices connect and drop. Filter those
    specific lines; keep everything else (requests, real errors).
    """

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        lower = msg.lower()
        return not (
            "socket.send() raised exception" in lower
            or "an existing connection was forcibly closed" in lower
            or "_call_connection_lost" in lower
        )


def main() -> None:
    import uvicorn

    # Drop the noisy WebSocket-disconnect lines at the source (uvicorn logger).
    logger = logging.getLogger("uvicorn")
    logger.addFilter(_WebsocketNoiseFilter())
    for child in (logging.getLogger("uvicorn.error"), logging.getLogger("uvicorn.access")):
        child.addFilter(_WebsocketNoiseFilter())

    host = os.environ.get("WEB_HOST", "127.0.0.1")
    port = int(os.environ.get("WEB_PORT", "8080"))
    uvicorn.run("webapp.server:app", host=host, port=port,
                reload=bool(os.environ.get("WEB_RELOAD")))


if __name__ == "__main__":
    main()
