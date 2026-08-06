"""REST + WebSocket API for the Looper web console.

Every CLI capability is here, plus live streaming:
  GET  /api/overview                  queue counts + engine snapshot
  GET  /api/projects                  configured projects (+ repo target)
  GET  /api/models                    model registry (secret-safe)
  GET  /api/tasks                     list tasks (filter by project/status)
  POST /api/tasks                     submit a task
  GET  /api/tasks/{id}                one task
  DELETE /api/tasks                   bulk-clear finished tasks (filterable)
  POST /api/tasks/{id}/approve        human approval gate: approve
  POST /api/tasks/{id}/reject         human approval gate: reject
  GET  /api/tasks/{id}/outputs        published artifacts (greenfield)
  GET  /api/tasks/{id}/outputs/raw    read one output file
  GET  /api/tasks/{id}/chat           chat history: ask the leader about this task
  POST /api/tasks/{id}/chat           ask a question (read-only — never alters the task)
  GET  /api/memory/{project}          per-project memory spine
  GET  /api/traces                    recent trace/log lines
  GET  /api/engine                    engine status
  POST /api/engine/start|stop         control the autonomous daemon
  WS   /api/ws                        live event stream (traces + heartbeat)
"""

from __future__ import annotations

import asyncio
import hmac

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect, UploadFile, File
from fastapi.responses import Response
from pydantic import BaseModel, Field

from loopeng.providers import ASSISTANT_LEADER_ALIAS, CEO_LEADER_ALIAS

from . import ceo, config_writer, services, shell, voice
from .events import bus

router = APIRouter(prefix="/api")


class LoginBody(BaseModel):
    username: str
    password: str


# ---- auth: sign-in / sign-out / who-am-I ------------------------------------
@router.post("/auth/login")
def auth_login(body: LoginBody, response: Response):
    """Verify username + password (constant-time) and issue the session
    cookie. Open to everyone — it IS the door."""
    from .server import (_AUTH_DISABLED, _AUTH_PASSWORD, _AUTH_USERNAME,
                         _SESSION_COOKIE, _SESSION_TTL, _sign_session)
    if _AUTH_DISABLED:
        return {"ok": True, "username": "local", "disabled": True}
    user_ok = hmac.compare_digest(body.username, _AUTH_USERNAME)
    pass_ok = hmac.compare_digest(body.password, _AUTH_PASSWORD)
    if not (user_ok and pass_ok):
        raise HTTPException(401, "Invalid username or password.")
    response.set_cookie(_SESSION_COOKIE, _sign_session(_AUTH_USERNAME),
                        httponly=True, samesite="lax", max_age=_SESSION_TTL)
    return {"ok": True, "username": _AUTH_USERNAME}


@router.post("/auth/logout")
def auth_logout(response: Response):
    from .server import _SESSION_COOKIE
    response.delete_cookie(_SESSION_COOKIE)
    return {"ok": True}


@router.get("/auth/me")
def auth_me(request: Request):
    from .server import _AUTH_DISABLED, _session_user
    if _AUTH_DISABLED:
        return {"authenticated": True, "username": "local", "disabled": True}
    user = _session_user(request.cookies)
    if user is None:
        raise HTTPException(401, "Not signed in.")
    return {"authenticated": True, "username": user}


class SubmitBody(BaseModel):
    project: str
    description: str = Field(min_length=1)
    verify: list[str] = Field(default_factory=list)
    loop: str | None = None


class RejectBody(BaseModel):
    reason: str = ""


class TaskPatchBody(BaseModel):
    description: str | None = None
    verify: list[str] | None = None


class ChatBody(BaseModel):
    message: str = Field(min_length=1)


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


@router.get("/loops")
def loops_list():
    """The execution-loop catalogue for the New Task dropdown (see loopeng/loops.py)."""
    from loopeng import loops
    return loops.all_loops()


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


@router.patch("/tasks/{task_id}")
def patch_task(task_id: str, body: TaskPatchBody):
    """Edit a task's brief / verify commands (how the user informs the leader)."""
    try:
        return services.update_task_description(
            task_id, body.description, body.verify)
    except KeyError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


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


@router.get("/tasks/{task_id}/summary")
def task_summary(task_id: str):
    s = services.task_summary(task_id)
    if s is None:
        raise HTTPException(404, f"no summary for {task_id}")
    return s


@router.get("/tasks/{task_id}/attachments")
def list_attachments(task_id: str):
    return {"task_id": task_id, "files": services.task_attachments(task_id)}


@router.post("/tasks/{task_id}/attachments")
async def upload_attachment(task_id: str, file: UploadFile = File(...)):
    data = await file.read()
    return services.add_attachment(task_id, file.filename or "file", data)


@router.get("/tasks/{task_id}/chat")
def task_chat_get(task_id: str):
    try:
        return services.task_chat_history(task_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc))


@router.post("/tasks/{task_id}/chat")
async def task_chat_post(task_id: str, body: ChatBody):
    try:
        return await services.ask_leader(task_id, body.message)
    except KeyError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except RuntimeError as exc:
        # the leader model call itself failed (e.g. no gateway reachable) —
        # a clean 502 beats a raw 500 for something this user-facing.
        raise HTTPException(502, f"couldn't reach the model: {exc}")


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
        return services.submit_task(body.project, body.description, body.verify,
                                    body.loop)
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


@router.get("/tasks/{task_id}/approval-brief")
def approval_brief(task_id: str):
    """Full "what am I approving" summary (item 1)."""
    brief = services.approval_brief(task_id)
    if brief is None:
        raise HTTPException(404, f"no task {task_id}")
    return brief


class ReworkBody(BaseModel):
    # Deliberately NO max_length: the user asked for an unlimited comment box.
    comments: str = Field(min_length=1)


@router.post("/tasks/{task_id}/rework")
def rework(task_id: str, body: ReworkBody):
    """Send the task back to the leader with feedback (item 1)."""
    try:
        return services.rework_task(task_id, body.comments)
    except KeyError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(409, str(exc))


class AnswerBody(BaseModel):
    answer: str = Field(min_length=1)


@router.post("/tasks/{task_id}/answer")
def answer(task_id: str, body: AnswerBody):
    """Answer the leader's question and resume the task (item 5)."""
    try:
        return services.answer_task(task_id, body.answer)
    except KeyError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(409, str(exc))


@router.get("/tasks/{task_id}/live")
def task_live(task_id: str):
    """Live pipeline state, agent thinking, commands and mind map (item 3)."""
    data = services.task_live(task_id)
    if data is None:
        raise HTTPException(404, f"no task {task_id}")
    return data


@router.get("/tasks/{task_id}/preview")
def task_preview(task_id: str):
    """Whether/how the published output can be previewed (item 2)."""
    info = services.preview_info(task_id)
    if info is None:
        raise HTTPException(404, f"no task {task_id}")
    return info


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


@router.delete("/tasks")
def clear_tasks(project: str | None = None, status: str | None = None):
    """Bulk-delete finished tasks, optionally scoped to the given project
    and/or status (matches whatever filter is active in the Tasks view).
    In-flight tasks are never touched, same as the single-task delete."""
    return services.clear_tasks(project, status)


@router.post("/tasks/{task_id}/rerun", status_code=201)
def rerun_task(task_id: str):
    try:
        return services.rerun_task(task_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(409, str(exc))


@router.post("/tasks/{task_id}/cancel")
def cancel_task(task_id: str):
    try:
        return services.cancel_task(task_id)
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


# ---- providers + assistant + memory + graph ------------------------------

@router.get("/providers")
def providers():
    """Full multi-vendor provider registry (secret-safe: no keys returned)."""
    return services.list_providers()


@router.put("/providers/{provider_id}/key")
def provider_key(provider_id: str, body: ProviderKeyBody):
    """Set a provider's API key: persisted to .env.local and made live in the
    process env immediately. Never echoes the key — only a masked confirmation.
    (Behind _AuthMiddleware like every /api/* route.)"""
    try:
        return services.set_provider_key(provider_id, body.key)
    except KeyError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.get("/assistant/models")
def assistant_models():
    """Assistant leader + worker presets for the chat/model pickers."""
    return services.assistant_models()


@router.get("/assistant/history")
def assistant_history():
    return services.assistant_history()


@router.delete("/assistant/history")
def assistant_clear():
    return services.assistant_clear()


class AssistantChatBody(BaseModel):
    message: str = Field(min_length=1)
    model: str = ASSISTANT_LEADER_ALIAS


@router.post("/assistant/chat")
async def assistant_chat_post(body: AssistantChatBody):
    try:
        return await services.assistant_chat(body.message, body.model)
    except ValueError as exc:
        raise HTTPException(502, str(exc))


@router.post("/assistant/upload")
async def assistant_upload_post(file: UploadFile):
    data = await file.read()
    if not data:
        raise HTTPException(400, "empty upload")
    try:
        return await services.assistant_upload(file.filename or "upload.bin", data)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except RuntimeError as exc:
        raise HTTPException(502, f"ingestion failed: {exc}")


@router.get("/memory-backend")
def memory_status():
    return services.memory_status()


@router.get("/graph")
def graph():
    """Knowledge/agent graph for the graphify view (nodes + edges)."""
    return services.memory_graph()


# ---- knowledge graph / platform "brain" (item 9) --------------------------

@router.get("/knowledge")
def knowledge():
    """Whole-platform typed graph: projects, tasks, deps, agents, memory."""
    return services.knowledge_graph()


@router.get("/knowledge/stats")
def knowledge_stats():
    return services.knowledge_stats()


@router.get("/knowledge/search")
def knowledge_search(q: str, limit: int = 30):
    return services.knowledge_search(q, limit)


@router.get("/knowledge/node/{node_id:path}")
def knowledge_node(node_id: str, depth: int = 1):
    """Bidirectional neighbourhood of one node (Obsidian-style backlinks)."""
    return services.knowledge_neighborhood(node_id, depth)


# ---- controlled shell access (item 7) -------------------------------------

@router.get("/shell/status")
def shell_status():
    """Whether shell access is on, and exactly what is allowlisted."""
    return shell.status()


@router.get("/shell/pending")
def shell_pending():
    """Commands waiting for the user's explicit per-command approval."""
    return shell.pending()


@router.get("/shell/audit")
def shell_audit(limit: int = 100):
    return shell.read_audit(limit)


class ShellRunBody(BaseModel):
    command: str = Field(min_length=1, max_length=500)
    cwd: str = ""


@router.post("/shell/run")
def shell_run(body: ShellRunBody):
    """Run an allowlisted command, or queue it for approval."""
    return shell.run(body.command, body.cwd)


@router.post("/shell/approve/{request_id}")
def shell_approve(request_id: str):
    """USER-ONLY: approve and execute a queued command."""
    try:
        return shell.approve_and_run(request_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(409, str(exc))


@router.post("/shell/deny/{request_id}")
def shell_deny(request_id: str):
    try:
        return shell.deny(request_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc))


# ---- CEO agent (orchestrator with real tool-calling) ----------------------

class CeoChatBody(BaseModel):
    message: str = Field(min_length=1)
    model: str = CEO_LEADER_ALIAS
    # Per-request human-in-the-loop gate for irreversible operations. Defaults
    # to False even when LOOP_CEO_ALLOW_WRITES is on.
    confirm_destructive: bool = False


class ProviderKeyBody(BaseModel):
    key: str = Field(min_length=1)


@router.get("/ceo/status")
def ceo_status():
    """Capability + safety posture of the CEO agent (for the UI banner)."""
    return ceo.status()


@router.get("/ceo/tools")
def ceo_tools():
    """Inventory of what the CEO agent can do, by safety tier."""
    return ceo.tool_inventory()


@router.get("/ceo/history")
def ceo_history():
    return ceo.load_history()


@router.delete("/ceo/history")
def ceo_history_clear():
    return ceo.clear_history()


@router.get("/ceo/audit")
def ceo_audit(limit: int = 100):
    """Append-only log of every tool call the CEO agent executed."""
    return ceo.read_audit(limit)


@router.post("/ceo/chat")
async def ceo_chat(request: Request, body: CeoChatBody):
    try:
        return await ceo.chat(body.message, model=body.model,
                              confirm_destructive=body.confirm_destructive,
                              engine_status=_engine(request).status())
    except RuntimeError as exc:
        raise HTTPException(502, str(exc))


# ---- voice (JARVIS-style spoken conversations with the CEO agent, item 4) --

class VoiceBody(BaseModel):
    text: str = Field(min_length=1)
    voice: str = voice.DEFAULT_VOICE


@router.get("/voice")
def voice_capabilities():
    """Capability banner for the CEO voice UI: TTS availability + voices."""
    return {"tts": voice.tts_available(), "voices": voice.voices(),
            "default_voice": voice.DEFAULT_VOICE}


@router.post("/voice/speak")
async def voice_speak(body: VoiceBody):
    """Text -> speech (MP3). The CEO's reply is read back through here."""
    try:
        audio = await voice.speak(body.text, voice=body.voice)
    except RuntimeError as exc:
        raise HTTPException(501, str(exc))
    from fastapi.responses import Response
    return Response(content=audio, media_type="audio/mpeg")


@router.post("/voice/transcribe")
async def voice_transcribe(file: UploadFile = File(...)):
    """Audio -> text. Best-effort via a gateway transcription endpoint; returns
    a clean not-available so the UI falls back to the browser Web Speech API."""
    try:
        from loopeng.gateway.openai_compatible import OpenAICompatibleGateway
        from loopeng.config import load as _load
        gw = OpenAICompatibleGateway(_load().gateway)
        try:
            result = await voice.transcribe_audio(file, gateway_client=gw)
        finally:
            try:
                await gw.aclose()
            except Exception:  # noqa: BLE001
                pass
        return result
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "text": ""}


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
    # the same auth gate enforced on /api/* by _AuthMiddleware must be
    # checked again here: a valid session cookie (browser) or bearer token
    # (Authorization header, or ?token= since browsers' native WebSocket API
    # cannot set custom headers on the handshake).
    from .server import _authed  # local import: avoids a server<->api cycle
    if _authed(websocket) is None:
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
