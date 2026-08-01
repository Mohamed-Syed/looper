"""Offline test for the web console's opt-in WEB_AUTH_TOKEN gate.

Found during a security audit: the console shipped with zero authentication on
every endpoint (including delete/rerun/engine-stop/GitHub-publishing), and the
example Docker Compose file published the port on ALL host interfaces
(`"8080:8080"`, not loopback-only) — on any machine with an exposed network
interface, that combination would let anyone on the network trigger real
GitHub pull requests through the configured token, authenticating as no one.

Fixed: an opt-in `WEB_AUTH_TOKEN` env var gates every `/api/*` HTTP call
(server.py's `_AuthMiddleware`) and the WebSocket feed (checked separately,
since WebSocket handshakes bypass Starlette's HTTP middleware entirely). This
test proves both halves. It MUST run in its own process: `_AUTH_TOKEN` is read
from the environment at module-import time in server.py, so the env var has to
be set before `webapp.server` is imported for the first time — exactly the
pattern this file follows (matching every other test's LOOP_HOME setup).

Run: python -m tests.test_webapp_auth
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="loop_web_auth_test_")
os.environ["LOOP_HOME"] = _TMP
os.environ.setdefault("LOOP_CONFIG_DIR",
                      str(Path(__file__).resolve().parent.parent / "config"))
_TOKEN = "test-only-token-not-a-real-secret"  # nosec B105 - test fixture
os.environ["WEB_AUTH_TOKEN"] = _TOKEN

FAILURES: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        print(f"  [OK ] {name}")
    else:
        FAILURES.append(f"{name} {detail}")
        print(f"  [FAIL] {name} {detail}")


def main() -> int:
    try:
        from fastapi.testclient import TestClient
    except ImportError:
        print("SKIP webapp auth test — fastapi not installed "
              "(pip install -r requirements-web.txt)")
        return 0

    from webapp.server import _AUTH_TOKEN, create_app

    check("server picked up WEB_AUTH_TOKEN from the environment",
          _AUTH_TOKEN == _TOKEN)

    app = create_app()
    with TestClient(app) as client:
        print("\nHTTP — unauthenticated requests are rejected")
        r = client.get("/api/projects")
        check("no Authorization header -> 401", r.status_code == 401, r.status_code)

        r = client.get("/api/projects",
                       headers={"Authorization": "Bearer wrong-token"})
        check("wrong token -> 401", r.status_code == 401, r.status_code)

        r = client.get("/api/projects",
                       headers={"Authorization": f"Bearer {_TOKEN}"})
        check("correct token -> 200", r.status_code == 200, r.status_code)
        check("response is the real project list", len(r.json()) >= 3)

        print("\nHTTP — endpoints outside /api stay open (no capability there)")
        check("/healthz needs no token",
              client.get("/healthz").status_code == 200)

        print("\nWebSocket — the handshake enforces the same token")
        # Starlette's WebSocketDisconnect on connect surfaces as a raised
        # exception, not a return value, from TestClient.websocket_connect.
        rejected = False
        try:
            with client.websocket_connect("/api/ws"):
                pass
        except Exception:
            rejected = True
        check("no token in the WS handshake -> connection refused", rejected)

        from loopeng.observability import trace
        seen = False
        try:
            with client.websocket_connect(f"/api/ws?token={_TOKEN}") as ws:
                trace("test.web.auth.event", marker="ok")
                for _ in range(20):
                    msg = ws.receive_json()
                    if msg.get("event") == "test.web.auth.event":
                        seen = True
                        break
        except Exception as exc:
            check("correct token in the WS handshake -> connects and streams",
                  False, str(exc))
        else:
            check("correct token in the WS handshake -> connects and streams",
                  seen)

    print()
    if FAILURES:
        print(f"FAILED ({len(FAILURES)}):")
        for f in FAILURES:
            print("  -", f)
        return 1
    print("WEBAPP AUTH TEST OK — /api/* and the WebSocket both enforce "
          "WEB_AUTH_TOKEN when it is set.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
