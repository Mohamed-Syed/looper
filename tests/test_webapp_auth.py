"""Offline test for the web console's sign-in gate (username + password).

The console ships with a real login page. Unless LOOPER_AUTH_DISABLED=1:

  * every /api/* call needs a valid session cookie (issued by POST
    /api/auth/login) OR a valid WEB_AUTH_TOKEN bearer (programmatic clients);
  * browser pages redirect to /login when no session is present;
  * the WebSocket feed enforces the same auth (cookie or ?token=), since WS
    handshakes bypass Starlette's HTTP middleware entirely.

This test proves all of it. It MUST run in its own process: the auth
constants are read from the environment at module-import time in server.py,
so the env vars have to be set before `webapp.server` is imported for the
first time — exactly the pattern this file follows.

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
_USER = "admin"
_PASS = "s3cret-password-for-tests"  # nosec B105 - test fixture
_TOKEN = "test-only-token-not-a-real-secret"  # nosec B105 - test fixture
os.environ["LOOPER_USERNAME"] = _USER
os.environ["LOOPER_PASSWORD"] = _PASS
os.environ["WEB_AUTH_TOKEN"] = _TOKEN
# deliberately NOT setting LOOPER_AUTH_DISABLED — this suite tests the gate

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

    from webapp.server import _AUTH_PASSWORD, _AUTH_USERNAME, create_app

    check("server picked up LOOPER_USERNAME/LOOPER_PASSWORD from the env",
          _AUTH_USERNAME == _USER and _AUTH_PASSWORD == _PASS)

    app = create_app()
    with TestClient(app) as client:
        print("\nHTTP — unauthenticated requests are rejected")
        r = client.get("/api/projects")
        check("no session, no token -> 401", r.status_code == 401, r.status_code)

        print("\nBearer token — programmatic clients (before any session)")
        r = client.get("/api/projects",
                       headers={"Authorization": "Bearer wrong-token"})
        check("wrong token -> 401", r.status_code == 401, r.status_code)
        r = client.get("/api/projects",
                       headers={"Authorization": f"Bearer {_TOKEN}"})
        check("correct token -> 200", r.status_code == 200, r.status_code)
        check("response is the real project list", len(r.json()) >= 3)

        print("\nPages — the sign-in page fronts the console")
        check("/login serves the sign-in page",
              client.get("/login").status_code == 200)
        check("unauthenticated / bounces to /login",
              client.get("/", follow_redirects=False).status_code == 302)
        check("/healthz stays open",
              client.get("/healthz").status_code == 200)

        print("\nWebSocket — the handshake enforces the same auth")
        # Starlette's WebSocketDisconnect on connect surfaces as a raised
        # exception, not a return value, from TestClient.websocket_connect.
        rejected = False
        try:
            with client.websocket_connect("/api/ws"):
                pass
        except Exception:
            rejected = True
        check("no auth in the WS handshake -> connection refused", rejected)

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

        print("\nSign-in — the session flow")
        r = client.post("/api/auth/login",
                        json={"username": _USER, "password": "wrong-pass"})
        check("wrong password -> 401", r.status_code == 401, r.status_code)

        r = client.post("/api/auth/login",
                        json={"username": "nobody", "password": _PASS})
        check("wrong username -> 401", r.status_code == 401, r.status_code)

        r = client.post("/api/auth/login",
                        json={"username": _USER, "password": _PASS})
        check("correct credentials -> 200 + session cookie",
              r.status_code == 200 and "looper_session" in r.cookies,
              r.status_code)
        session = r.cookies.get("looper_session")
        check("session cookie carries a signed payload",
              bool(session) and len(session.split("|")) == 3)

        r = client.get("/api/auth/me")
        check("/api/auth/me reports the signed-in username",
              r.status_code == 200 and r.json().get("username") == _USER,
              r.status_code)

        r = client.get("/api/projects")
        check("session cookie unlocks /api/*", r.status_code == 200, r.status_code)

        print("\nSign-out — the session dies")
        r = client.post("/api/auth/logout")
        check("logout -> 200", r.status_code == 200, r.status_code)
        r = client.get("/api/projects")
        check("after logout -> 401 again", r.status_code == 401, r.status_code)

        print("\nPassword-only mode — no WEB_AUTH_TOKEN configured")
        # The old opt-in semantics made an UNSET bearer token mean "open".
        # In password mode that must NOT open the gate — the regression that
        # would leave the console wide open when only login is configured.
        import webapp.server as _srv
        _saved_token = _srv._AUTH_TOKEN
        _srv._AUTH_TOKEN = ""
        client.cookies.clear()
        r = client.get("/api/projects")
        check("no session, no token -> 401 (password mode)",
              r.status_code == 401, r.status_code)
        r = client.get("/", follow_redirects=False)
        check("/ bounces to /login (password mode)",
              r.status_code == 302, r.status_code)
        r = client.post("/api/auth/login",
                        json={"username": _USER, "password": _PASS})
        check("login still works (password mode)", r.status_code == 200,
              r.status_code)
        r = client.get("/api/projects")
        check("session unlocks /api/* (password mode)",
              r.status_code == 200, r.status_code)
        _srv._AUTH_TOKEN = _saved_token

    print()
    if FAILURES:
        print(f"FAILED ({len(FAILURES)}):")
        for f in FAILURES:
            print("  -", f)
        return 1
    print("WEBAPP AUTH TEST OK — sign-in page, session cookie, bearer token "
          "and the WebSocket feed all enforce the gate.")
    return 0

if __name__ == "__main__":
    sys.exit(main())
