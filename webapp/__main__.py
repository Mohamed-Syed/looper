"""`python -m webapp` — start the web console with a bundled dev server."""

from __future__ import annotations

import os

# Load local secrets from .env (git-ignored) into the environment BEFORE any
# loopeng/config reads os.environ. Safe no-op if python-dotenv is absent or the
# file is missing.
try:
    from dotenv import load_dotenv
    load_dotenv()  # reads ./.env by default
except Exception:  # noqa: BLE001
    pass


def main() -> None:
    import uvicorn
    host = os.environ.get("WEB_HOST", "127.0.0.1")
    port = int(os.environ.get("WEB_PORT", "8080"))
    uvicorn.run("webapp.server:app", host=host, port=port,
                reload=bool(os.environ.get("WEB_RELOAD")))


if __name__ == "__main__":
    main()
