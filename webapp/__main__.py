"""`python -m webapp` — start the web console with a bundled dev server."""

from __future__ import annotations

import os


def main() -> None:
    import uvicorn
    host = os.environ.get("WEB_HOST", "127.0.0.1")
    port = int(os.environ.get("WEB_PORT", "8080"))
    uvicorn.run("webapp.server:app", host=host, port=port,
                reload=bool(os.environ.get("WEB_RELOAD")))


if __name__ == "__main__":
    main()
