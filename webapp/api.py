"""REST + WebSocket API for the Looper web console.

Every CLI capability is here, plus live streaming:
  GET  /api/overview                  queue counts + engine snapshot
  GET  /api/projects                  configured projects (+ repo target)
  GET  /api/models                    model registry (secret-safe)
  GET  /api/tasks                     list tasks (filter by project/status)
  POST /api/tasks                     submit a task
  GET  /api/tasks/{id}                one task
  POST /api/tasks/{id}/approve        human approval gate: approve
  POST /api/tasks/{id}/reject         human approval gate: reject
  GET  /api/tasks/{id}/outputs        published artifacts (greenfield)
  GET  /api/tasks/{id}/outputs/raw    read one output file
  GET  /api/memory/{project}          per-project memory spine
  GET  /api/traces                    recent trace/log lines
  GET  /api/engine                    engine status
  POST /api/engine/start|stop         control the autonomous daemon
  WS   /api/ws                        live event stream (traces + heartbeat)
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from . import config_writer, services
from .events import bus

router = APIRouter(prefix="/api")


class SubmitBody(BaseModel):
    project: str
    description: str = Field(min_length=1)
    verify: list[str] = Field(default_factory=list)


class RejectBody(BaseModel):
    reason: str = ""


class MemoryBody(BaseModel):
    content: str = ""


class ProjectPatch(BaseModel):
    name: str | None = None
    leader: str | None = None
    worker: str | None = None
    verify: list[str] | None = None
    worker_concurrency: int | None = None
    effort: str | None = None
    approval_mode: str | None = None


class ProjectCreate(BaseModel):
    id: str = Field(min_length=1)
    name: str = ""
    leader: str = Field(min_length=1)
    worker: str = Field(min_length=1)
    approval_mode: str = "required"
    verify: list[str] = Field(default_factory=list)
    worker_concurrency: int = 3


def _engine(request: Request):
    return request.app.state.engine


# ---- read endpoints -------------------------------------------------------

@router.get("/overview")
def overview(request: Request, since: float | None = None,
             until: float | None = None):
    ov = services.overview(since, until)
    ov["engine"] = _engine(request).status()
    return ov


@router.get("/projects")
def projects():
    return services.list_projects()


@router.get("/models")
def models():
    return services.list_models()


@router.get("/tasks")
def tasks(project: str | None = None, status: str | None = None,
          limit: int = 200):
    return services.list_tasks(project, status, limit)


@router.get("/tasks/{task_id}")
def task(task_id: str):
    t = services.get_task(task_id)
    if not t:
        raise HTTPException(404, f"no task {task_id}")
    return t


@router.get("/tasks/{task_id}/outputs")
def outputs(task_id: str):
    o = services.task_outputs(task_id)
    if o is None:
        raise HTTPException(404, f"no task {task_id}")
    return o


@router.get("/tasks/{task_id}/outputs/raw")
def output_raw(task_id: str, path: str):
    try:
        content = services.read_output_file(task_id, path)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if content is None:
        raise HTTPException(404, "file not found")
    return {"task_id": task_id, "path": path, "content": content}


@router.get("/memory/{project}")
def memory(project: str):
    try:
        return {"project": project, "memory": services.project_memory(project)}
    except KeyError as exc:
        raise HTTPException(404, str(exc))


@router.get("/traces")
def traces(limit: int = 200):
    # prefer the live ring buffer; fall back to on-disk jsonl
    live = bus.recent(limit)
    if live:
        return live
    return services.recent_log_lines(limit)


# ---- write endpoints ------------------------------------------------------

@router.post("/tasks", status_code=201)
def submit(body: SubmitBody):
    try:
        return services.submit_task(body.project, body.description, body.verify)
    except KeyError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.post("/tasks/{task_id}/approve")
def approve(task_id: str):
    try:
        return services.approve_task(task_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(409, str(exc))


@router.post("/tasks/{task_id}/reject")
def reject(task_id: str, body: RejectBody):
    try:
        return services.reject_task(task_id, body.reason)
    except KeyError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(409, str(exc))


@router.delete("/tasks/{task_id}")
def delete_task(task_id: str):
    try:
        return services.delete_task(task_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(409, str(exc))


@router.post("/tasks/{task_id}/rerun", status_code=201)
def rerun_task(task_id: str):
    try:
        return services.rerun_task(task_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(409, str(exc))


# ---- memory (read + write) ------------------------------------------------

@router.put("/memory/{project}")
def write_memory(project: str, body: MemoryBody):
    try:
        return services.write_project_memory(project, body.content)
    except KeyError as exc:
        raise HTTPException(404, str(exc))


# ---- project CRUD ---------------------------------------------------------

@router.post("/projects", status_code=201)
def create_project(body: ProjectCreate):
    try:
        return config_writer.create_project(
            body.id, body.name, body.leader, body.worker,
            body.approval_mode, body.verify, body.worker_concurrency)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.patch("/projects/{project_id}")
def update_project(project_id: str, body: ProjectPatch):
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    try:
        return config_writer.update_project(project_id, patch)
    except KeyError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.delete("/projects/{project_id}")
def delete_project(project_id: str):
    try:
        return config_writer.delete_project(project_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


# ---- engine control -------------------------------------------------------

@router.get("/engine")
def engine_status(request: Request):
    return _engine(request).status()


@router.post("/engine/start")
async def engine_start(request: Request):
    return await _engine(request).start()


@router.post("/engine/stop")
async def engine_stop(request: Request):
    return await _engine(request).stop()


# ---- live stream ----------------------------------------------------------

@router.websocket("/ws")
async def ws(websocket: WebSocket):
    # WebSocket handshakes bypass HTTP middleware entirely in Starlette, so
    # the same WEB_AUTH_TOKEN gate enforced on /api/* by _AuthMiddleware must
    # be checked again here. Browsers' native WebSocket API cannot set custom
    # headers, so the token also arrives as a query param; the Authorization
    # header is honored too for non-browser clients (tests, curl, a proxy).
    from .server import _token_ok  # local import: avoids a server<->api cycle
    if not _token_ok(websocket):
        await websocket.close(code=4401)  # 4401: private-use "unauthorized"
        return
    await websocket.accept()
    q = bus.subscribe()
    try:
        # backfill recent history so the feed is populated immediately
        for record in bus.recent(50):
            await websocket.send_json(record)
        while True:
            try:
                record = await asyncio.wait_for(q.get(), timeout=15)
                await websocket.send_json(record)
            except asyncio.TimeoutError:
                # keepalive ping so proxies don't drop an idle socket
                await websocket.send_json({"event": "keepalive"})
    except WebSocketDisconnect:
        pass
    except Exception:  # noqa: BLE001  # nosec B110
        pass
    finally:
        bus.unsubscribe(q)
