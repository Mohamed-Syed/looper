"""Offline web API test — exercises the FastAPI console end to end with no
network, no tokens, no real models. Proves the REST surface, the human approval
gate over HTTP, the model registry's secret-safety, and the live event bus.

Run: python -m tests.test_webapp
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="loop_web_test_")
os.environ["LOOP_HOME"] = _TMP
os.environ.setdefault("LOOP_CONFIG_DIR",
                      str(Path(__file__).resolve().parent.parent / "config"))


def main() -> int:
    try:
        from fastapi.testclient import TestClient
    except ImportError:
        print("SKIP webapp test — fastapi not installed "
              "(pip install -r requirements-web.txt)")
        return 0

    from webapp.server import create_app

    app = create_app()
    with TestClient(app) as client:
        # health
        assert client.get("/healthz").json() == {"ok": True}

        # projects — the three shipped defaults must be present
        projects = client.get("/api/projects").json()
        ids = {p["id"] for p in projects}
        assert {"project1", "project2", "project3"} <= ids, ids

        # models — secret-safe: never expose a raw api_key value
        models = client.get("/api/models").json()
        assert models, "no models parsed from litellm.yaml"
        for m in models:
            assert "api_key" not in m
            assert set(m) >= {"alias", "model", "key_env", "key_set", "fallbacks"}

        # overview + engine snapshot
        ov = client.get("/api/overview").json()
        assert "counts" in ov and "engine" in ov
        assert ov["engine"]["running"] is False

        # submit a task
        r = client.post("/api/tasks", json={
            "project": "project1",
            "description": "web test task",
            "verify": ["python -m compileall -q ."]})
        assert r.status_code == 201, r.text
        task = r.json()
        tid = task["id"]
        assert task["status"] == "pending"

        # bad project rejected
        assert client.post("/api/tasks", json={
            "project": "nope", "description": "x"}).status_code == 404
        # empty description rejected (pydantic min_length)
        assert client.post("/api/tasks", json={
            "project": "project1", "description": ""}).status_code == 422

        # fetch it back + filter
        got = client.get(f"/api/tasks/{tid}").json()
        assert got["id"] == tid
        listed = client.get("/api/tasks?project=project1").json()
        assert any(t["id"] == tid for t in listed)

        # approval gate guard: a pending task cannot be approved
        assert client.post(f"/api/tasks/{tid}/approve").status_code == 409

        # simulate the pipeline reaching the human gate, then approve over HTTP
        from loopeng.config import load
        from loopeng.state import Store
        store = Store(load().paths.db)
        store.init()
        t = store.get(tid)
        t.status = "awaiting_approval"
        store.update(t)

        appr = client.post(f"/api/tasks/{tid}/approve")
        assert appr.status_code == 200, appr.text
        assert appr.json()["status"] == "approved"

        # reject flow on a fresh task
        r2 = client.post("/api/tasks", json={
            "project": "project2", "description": "to reject"}).json()
        t2 = store.get(r2["id"]); t2.status = "awaiting_approval"; store.update(t2)
        rej = client.post(f"/api/tasks/{r2['id']}/reject",
                          json={"reason": "not needed"})
        assert rej.status_code == 200 and rej.json()["status"] == "blocked"

        # memory + traces endpoints respond
        assert "memory" in client.get("/api/memory/project1").json()
        assert isinstance(client.get("/api/traces").json(), list)

        # unknown project rejected on BOTH memory endpoints (found during
        # audit: the read side had no such check, letting a project id like
        # "..\\some_file" resolve outside the memory dir on Windows, where
        # pathlib treats backslash as a separator — arbitrary file read)
        assert client.get("/api/memory/no-such-project").status_code == 404
        assert client.put("/api/memory/no-such-project",
                          json={"content": "x"}).status_code == 404

        # ---- NEW: dashboard grouping + drilldown ids ----------------------
        ov2 = client.get("/api/overview").json()
        assert "grouped" in ov2 and "group_ids" in ov2
        assert set(ov2["grouped"]) >= {"total", "published", "waiting",
                                       "in_flight", "failed"}
        # time-range filter accepted
        assert client.get("/api/overview?since=0&until=99999999999").status_code == 200

        # ---- NEW: task delete + rerun -------------------------------------
        r3 = client.post("/api/tasks", json={
            "project": "project1", "description": "to delete"}).json()
        assert client.delete(f"/api/tasks/{r3['id']}").status_code == 200
        assert client.get(f"/api/tasks/{r3['id']}").status_code == 404
        # rerun a terminal task
        r4 = client.post("/api/tasks", json={
            "project": "project1", "description": "to rerun"}).json()
        t4 = store.get(r4["id"]); t4.status = "failed"; store.update(t4)
        rr = client.post(f"/api/tasks/{r4['id']}/rerun")
        assert rr.status_code == 201 and rr.json()["status"] == "pending"
        # can't rerun a non-terminal task
        assert client.post(f"/api/tasks/{r4['id']}/rerun").status_code == 409

        # ---- NEW: memory write --------------------------------------------
        wm = client.put("/api/memory/project1",
                        json={"content": "custom memory note"})
        assert wm.status_code == 200
        assert "custom memory note" in client.get(
            "/api/memory/project1").json()["memory"]

        # ---- NEW: project CRUD (rename, approval mode, models, add/del) ---
        created = client.post("/api/projects", json={
            "id": "webtestproj", "name": "Web Test Project",
            "leader": "qwen-coder-local", "worker": "qwen-coder-local",
            "approval_mode": "auto", "verify": ["python -m compileall -q ."]})
        assert created.status_code == 201, created.text
        assert created.json()["approval_mode"] == "auto"
        # duplicate id rejected
        assert client.post("/api/projects", json={
            "id": "webtestproj", "name": "dup", "leader": "qwen-coder-local",
            "worker": "qwen-coder-local"}).status_code == 400
        # rename + change approval method + swap model
        patched = client.patch("/api/projects/webtestproj", json={
            "name": "Renamed Project", "approval_mode": "plan",
            "leader": "qwen-coder-local"})
        assert patched.status_code == 200, patched.text
        assert patched.json()["name"] == "Renamed Project"
        assert patched.json()["approval_mode"] == "plan"
        # invalid model alias rejected
        assert client.patch("/api/projects/webtestproj", json={
            "leader": "no-such-model"}).status_code == 400
        # invalid approval mode rejected
        assert client.patch("/api/projects/webtestproj", json={
            "approval_mode": "nonsense"}).status_code == 400
        # delete it
        assert client.delete("/api/projects/webtestproj").status_code == 200
        assert not any(p["id"] == "webtestproj"
                       for p in client.get("/api/projects").json())

        # live WebSocket: a trace event reaches a subscriber
        from loopeng.observability import trace
        with client.websocket_connect("/api/ws") as ws:
            trace("test.web.event", marker="ok")
            seen = False
            for _ in range(20):
                msg = ws.receive_json()
                if msg.get("event") == "test.web.event":
                    seen = True
                    break
            assert seen, "trace event did not reach the websocket"

    print("WEBAPP TEST OK — REST, approval gate, model secret-safety, "
          "and live WebSocket feed all verified.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
