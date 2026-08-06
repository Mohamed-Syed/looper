"""Service layer — read/write helpers the API exposes.

Thin functions over the loopeng core (config, Store, memory, litellm registry).
Keeps `api.py` declarative and makes each capability independently testable.
Everything here is provider-agnostic and secret-safe: model API keys are read
from the environment by the gateway, never surfaced through these endpoints.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import yaml

from loopeng.config import CONFIG_DIR, load
from loopeng.loop import approve_task as _approve_task_core
from loopeng.loop import reject_task as _reject_task_core
from loopeng import loops
from loopeng.memory import ProjectMemory
from loopeng.models import (PAUSED_STATES, PIPELINE_STAGES, STAGE_LABEL,
                            TERMINAL_STATES, Task, _task_can_cancel)
from loopeng.state import Store

from . import chat as task_chat

# Lifecycle order for progress rendering in the UI.
LIFECYCLE = [
    "pending", "checkout", "planning", "working", "verifying", "securing",
    "reviewing", "awaiting_approval", "approved", "publishing", "published",
]


def _store() -> Store:
    cfg = load()
    cfg.paths.ensure()
    store = Store(cfg.paths.db)
    store.init()
    return store


# ---- projects -------------------------------------------------------------

def list_projects() -> list[dict]:
    cfg = load()
    out = []
    for pid, p in sorted(cfg.projects.items()):
        out.append({
            "id": p.id,
            "name": p.name,
            "leader": p.leader,
            "worker": p.worker,
            "worker_concurrency": p.worker_concurrency,
            "effort": p.effort,
            "verify": p.verify,
            "require_approval": p.require_approval,
            "approval_mode": getattr(p, "approval_mode", "required"),
            "repository": ({
                "url": p.repository.url,
                "base_branch": p.repository.base_branch,
                "publish": p.repository.publish,
                "branch_prefix": p.repository.branch_prefix,
                "token_env": p.repository.token_env,
                "token_set": bool(os.environ.get(p.repository.token_env, "")),
            } if p.repository else None),
        })
    return out


# ---- tasks ----------------------------------------------------------------

def _task_dict(t: Task) -> dict:
    try:
        idx = LIFECYCLE.index(t.status)
        progress = round((idx / (len(LIFECYCLE) - 1)) * 100)
    except ValueError:
        progress = 100 if t.status in TERMINAL_STATES else 0
    return {
        "id": t.id,
        "display_id": t.display_id,
        "project_id": t.project_id,
        "description": t.description,
        "verify_commands": t.verify_commands,
        "status": t.status,
        "attempts": t.attempts,
        "result": t.result,
        "activity": t.activity,
        "stage": t.stage,
        "agent": t.agent,
        "thinking": t.thinking,
        "question": t.question,
        "loop": t.loop,
        "stage_label": STAGE_LABEL.get(t.stage or t.status, t.status),
        "progress": progress,
        "created_at": t.created_at,
        "updated_at": t.updated_at,
        "terminal": t.status in TERMINAL_STATES,
        "paused": t.status in PAUSED_STATES,
        "awaiting_approval": t.status == "awaiting_approval",
        "needs_input": t.status == "needs_input",
        "plan_gate": t.status == "awaiting_approval"
        and t.result.startswith("[PLAN_GATE]"),
        "can_delete": t.status in TERMINAL_STATES or t.status == "pending",
        "can_rerun": t.status in TERMINAL_STATES,
        # Rework is offered wherever the task is at rest — a gate, a question,
        # or finished. Never mid-flight.
        "can_rework": t.status in (PAUSED_STATES | TERMINAL_STATES | {"pending"}),
        "can_cancel": _task_can_cancel(t.status),
    }


def list_tasks(project: str | None = None, status: str | list[str] | None = None,
               limit: int = 200) -> list[dict]:
    """List tasks, optionally filtered by project and/or status.

    `status` accepts a single status string or a collection of statuses
    (the monitor view polls several in-flight states in one call).
    """
    tasks = _store().all()
    if project:
        tasks = [t for t in tasks if t.project_id == project]
    if status:
        if isinstance(status, str) and "," in status:
            wanted = {s.strip() for s in status.split(",") if s.strip()}
        elif isinstance(status, (list, tuple, set)):
            wanted = set(status)
        else:
            wanted = {status}
        tasks = [t for t in tasks if t.status in wanted]
    return [_task_dict(t) for t in tasks[:limit]]


def get_task(task_id: str) -> dict | None:
    t = _store().get(task_id)
    return _task_dict(t) if t else None


def counts() -> dict:
    return _store().counts()


def submit_task(project: str, description: str,
                verify: list[str] | None = None,
                loop: str | None = None) -> dict:
    cfg = load()
    if project not in cfg.projects:
        raise KeyError(f"unknown project '{project}'")
    if not description or not description.strip():
        raise ValueError("description is required")
    store = _store()
    task = Task(description=description.strip(), project_id=project,
                verify_commands=[v for v in (verify or []) if v.strip()],
                loop=loops.normalize(loop))
    store.add(task)
    return _task_dict(task)


def approve_task(task_id: str) -> dict:
    """Approve a task at the human gate.

    Delegates to loopeng.loop.approve_task — the single implementation shared
    with the CLI, so the plan-gate vs. publish-gate distinction can never drift
    out of sync between the two surfaces.
    """
    cfg = load()
    store = _store()
    t = _approve_task_core(store, cfg, task_id)
    return _task_dict(t)


def rework_task(task_id: str, comments: str) -> dict:
    """Send a task back to the leader with the user's feedback (item 1).

    The counterpart to `approve_task`. Instead of publishing, the user's
    comments are attached to the brief and the task is requeued so the leader
    re-plans and reassigns to its workers. Comments are NOT length-limited —
    the user asked explicitly for an unbounded field.

    Any saved plan is discarded: reworking means the previous plan was wrong,
    so reusing it would defeat the point. Allowed from the approval gate, from
    `needs_input`, and from finished tasks (a published result can still be
    sent back for another pass).
    """
    text = (comments or "").strip()
    if not text:
        raise ValueError("rework requires comments — tell the leader what to change")
    store = _store()
    t = store.get(task_id)
    if not t:
        raise KeyError(f"no task {task_id}")
    allowed = PAUSED_STATES | TERMINAL_STATES | {"pending"}
    if t.status not in allowed:
        raise ValueError(
            f"task {t.id} is '{t.status}' (in-flight) — wait for it to reach a "
            f"gate before requesting rework")

    stamp = time.strftime("%Y-%m-%d %H:%M")
    t.description = (
        f"{t.description}\n\n--- REWORK REQUESTED BY USER ({stamp}) ---\n{text}")
    t.question = ""
    t.result = ""
    t.activity = "Rework requested — leader re-planning"
    t.attempts = 0
    store.update(t)

    # Drop the stale plan + any plan-gate approval so the leader genuinely
    # re-plans against the new feedback instead of resuming the rejected one.
    cfg = load()
    for sub, name in (("plan_pending", f"{task_id}.json"),
                      ("plan_approved", f"{task_id}.json")):
        try:
            p = cfg.paths.home / sub / name
            if p.exists():
                p.unlink()
        except Exception:
            pass

    store.requeue(task_id)
    _append_task_summary(task_id, f"**Rework requested by user:** {text}")
    return _task_dict(store.get(task_id))


def answer_task(task_id: str, answer: str) -> dict:
    """Answer a leader question and resume the task (item 5).

    A task parked in `needs_input` is waiting on the user. Their reply is
    appended to the brief so the leader has it in context, the question is
    cleared, and the task is requeued to continue from where it stopped.
    """
    text = (answer or "").strip()
    if not text:
        raise ValueError("answer cannot be empty")
    store = _store()
    t = store.get(task_id)
    if not t:
        raise KeyError(f"no task {task_id}")
    if t.status != "needs_input":
        raise ValueError(
            f"task {t.id} is '{t.status}' — it is not waiting on an answer")
    stamp = time.strftime("%Y-%m-%d %H:%M")
    new_desc = (
        f"{t.description}\n\n--- USER ANSWERED ({stamp}) ---\n"
        f"Leader asked: {t.question}\nUser replied: {text}")
    # Atomic: only applies while the row is still needs_input, so a duplicate
    # or concurrent answer loses cleanly instead of being applied twice.
    applied = store.answer(task_id, new_desc, "Answer received — resuming")
    if not applied:
        cur = store.get(task_id)
        raise ValueError(
            f"task {task_id} is '{cur.status if cur else 'gone'}' — already resumed (refreshing)")
    # NOTE: no separate store.requeue() — Store.answer already performed the
    # whole needs_input -> pending transition (incl. verify_commands='[]') in
    # one atomic UPDATE, so there is no window where the daemon could claim
    # the task with stale verify commands.
    _append_task_summary(task_id, f"**User answered the leader:** {text}")
    return _task_dict(store.get(task_id))


def _append_task_summary(task_id: str, line: str) -> None:
    """Append to the per-task summary without going through the loop."""
    try:
        p = (load().paths.home / "assistant" / "task_summaries"
             / f"{task_id}.md")
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as fh:
            fh.write(f"- `{time.strftime('%H:%M:%S')}` {line}\n")
    except Exception:
        pass


def approval_brief(task_id: str) -> dict | None:
    """Everything the user needs in order to decide approve-vs-rework (item 1).

    The user's complaint was that the approval gate said "approve?" without
    saying what it was approving. This assembles the full picture: what the
    task was, what the leader actually did, what the gates found, which files
    were produced, and what is still outstanding.
    """
    store = _store()
    t = store.get(task_id)
    if not t:
        return None
    cfg = load()

    plan_steps: list[str] = []
    try:
        pp = cfg.paths.home / "plan_pending" / f"{task_id}.json"
        if pp.exists():
            data = json.loads(pp.read_text(encoding="utf-8"))
            plan_steps = [s.get("title", "") for s in data.get("subtasks", [])]
    except Exception:
        pass

    outputs = task_outputs(task_id) or {}
    files = outputs.get("files", [])

    summary_md = ""
    try:
        sp = cfg.paths.home / "assistant" / "task_summaries" / f"{task_id}.md"
        if sp.exists():
            summary_md = sp.read_text(encoding="utf-8")[-8000:]
    except Exception:
        pass

    result = t.result or ""
    is_plan_gate = result.startswith("[PLAN_GATE]")
    issues: list[str] = []
    low = result.lower()
    for marker, label in (("verification failed", "Verification failed"),
                          ("security gate failed", "Security gate failed"),
                          ("[needs_input]", "Leader asked a question")):
        if marker in low:
            issues.append(label)

    return {
        "task_id": t.id,
        "project_id": t.project_id,
        "status": t.status,
        "stage": t.stage,
        "gate": "plan" if is_plan_gate else "publish",
        "what_you_are_approving": (
            "The leader's PLAN, before any code is written."
            if is_plan_gate else
            "The finished build, before it is published."),
        "description": t.description,
        "plan_steps": plan_steps,
        "completed": [ln for ln in summary_md.splitlines()
                      if ln.startswith("- `")][-40:],
        "files_produced": files,
        "file_count": len(files),
        "gates": {
            "verification": "passed" if not is_plan_gate and
                            "verification failed" not in low else
                            ("n/a — plan gate" if is_plan_gate else "failed"),
            "security": "passed" if not is_plan_gate and
                        "security gate failed" not in low else
                        ("n/a — plan gate" if is_plan_gate else "failed"),
        },
        "issues": issues,
        "outstanding": (
            ["Code has not been written yet — this is a plan-only approval."]
            if is_plan_gate else
            ([] if files else ["No output files were produced."])),
        "result": result[:4000],
        "summary_markdown": summary_md,
    }


def delete_task(task_id: str) -> dict:
    store = _store()
    t = store.get(task_id)
    if not t:
        raise KeyError(f"no task {task_id}")
    if not (t.status in TERMINAL_STATES or t.status == "pending"):
        raise ValueError(
            f"task {t.id} is '{t.status}' (in-flight) — cannot delete now")
    store.delete(task_id)
    # Remove the leader's live session summary for this task (kept in lockstep
    # with the task per the requirement: clearing a task clears its summary).
    try:
        sp = load().paths.home / "assistant" / "task_summaries" / f"{task_id}.md"
        if sp.exists():
            sp.unlink()
    except Exception:
        pass
    # The leader chat lives for the task's lifetime and dies WITH it (item 11).
    task_chat.delete_chat(task_id)
    return {"deleted": task_id}


def cancel_task(task_id: str) -> dict:
    """Cancel an in-flight task: mark it failed so the daemon stops processing it."""
    store = _store()
    t = store.get(task_id)
    if not t:
        raise KeyError(f"no task {task_id}")
    if not _task_can_cancel(t.status):
        raise ValueError(
            f"task {t.id} is '{t.status}' — cannot cancel (terminal or awaiting approval)")
    t.status = "failed"
    t.result = "Cancelled by user."
    t.terminal = True
    t.activity = "Cancelled by user"
    t.stage = "failed"
    t.updated_at = time.time()
    store.update(t)
    return _task_dict(t)


def clear_tasks(project: str | None = None, status: str | None = None) -> dict:
    """Bulk-delete finished tasks (same eligibility as delete_task: terminal
    or pending — never anything in-flight). Used by the "Clear finished"
    button so users aren't stuck deleting a long history one row at a time."""
    store = _store()
    tasks = store.all()
    if project:
        tasks = [t for t in tasks if t.project_id == project]
    if status:
        tasks = [t for t in tasks if t.status == status]
    deleted, skipped = [], 0
    for t in tasks:
        if t.status in TERMINAL_STATES or t.status == "pending":
            store.delete(t.id)
            deleted.append(t.id)
            # keep the leader summary in lockstep with the task
            try:
                sp = load().paths.home / "assistant" / "task_summaries" / f"{t.id}.md"
                if sp.exists():
                    sp.unlink()
            except Exception:
                pass
            task_chat.delete_chat(t.id)
        else:
            skipped += 1
    return {"deleted": deleted, "deleted_count": len(deleted), "skipped_in_flight": skipped}


def rerun_task(task_id: str) -> dict:
    store = _store()
    t = store.get(task_id)
    if not t:
        raise KeyError(f"no task {task_id}")
    if t.status not in TERMINAL_STATES:
        raise ValueError(
            f"task {t.id} is '{t.status}' — only finished tasks can be re-run")
    store.requeue(task_id)
    return _task_dict(store.get(task_id))


def update_task_description(task_id: str, description: str,
                            verify: list[str] | None = None) -> dict:
    """Edit a task's brief (and optionally its verify commands) before rerun.

    This is how the user *informs the leader* of a changed requirement without
    writing any code themselves — the leader re-plans from the new description
    on the next run. Only safe states (pending or terminal) are editable; an
    in-flight task's brief is frozen to avoid a mid-flight context switch.
    """
    store = _store()
    t = store.get(task_id)
    if not t:
        raise KeyError(f"no task {task_id}")
    if t.status not in (TERMINAL_STATES | {"pending"}):
        raise ValueError(
            f"task {t.id} is '{t.status}' (in-flight) — finish or rerun first")
    if not description or not description.strip():
        raise ValueError("description is required")
    t.description = description.strip()
    if verify is not None:
        t.verify_commands = [v for v in verify if v.strip()]
    store.update(t)
    # A changed brief must re-plan from scratch, so drop any saved plan that a
    # prior run persisted (resume-from-failure would otherwise reuse a stale
    # plan that no longer matches the new description).
    try:
        plan_file = (load().paths.home / "plan_pending" / f"{task_id}.json")
        if plan_file.exists():
            plan_file.unlink()
    except Exception:
        pass
    return _task_dict(t)


def reject_task(task_id: str, reason: str = "") -> dict:
    store = _store()
    t = _reject_task_core(store, task_id, reason)
    return _task_dict(t)


# ---- task chat (read-only Q&A grounded in the task's actual result) -------

def task_chat_history(task_id: str) -> list[dict]:
    t = _store().get(task_id)
    if not t:
        raise KeyError(f"no task {task_id}")
    return task_chat.read_chat(load(), task_id)


async def ask_leader(task_id: str, question: str) -> dict:
    """Talk to the leader about a task — available for the task's lifetime.

    If the task is parked in `needs_input`, the user's message IS the answer:
    the leader replies AND the task is automatically resumed from where it
    stopped. That is the loop the user asked for — get pinged, open the chat,
    reply, work continues — with no separate "resume" button to remember.
    """
    t = _store().get(task_id)
    if not t:
        raise KeyError(f"no task {task_id}")
    if not question or not question.strip():
        raise ValueError("question is required")
    was_blocked = t.status == "needs_input"
    text = question.strip()
    # Resume FIRST, reply second: if the gateway is down, the user's answer
    # must not be lost — it is appended to the brief atomically, and the task
    # resumes; the reply failing only costs the chat bubble, not the answer.
    resumed = False
    if was_blocked:
        try:
            answer_task(task_id, text)
            resumed = True
        except Exception:
            resumed = False      # already resumed elsewhere — reply anyway
    reply = await task_chat.ask(load(), t, text)
    return {"reply": reply, "resumed": resumed}


# ---- memory ---------------------------------------------------------------

def project_memory(project: str) -> str:
    """Read a project's memory spine.

    `project` arrives as a raw URL path segment. Unlike the write path (which
    already rejects unknown ids), this had no such check — a project id like
    `..\\some_secret_file` resolves outside the memory directory on Windows,
    where pathlib treats backslash as a separator, giving arbitrary file read.
    Constraining to configured project ids (always a safe a-z0-9_- slug per
    config_writer._ID_RE) closes that off.
    """
    cfg = load()
    if project not in cfg.projects:
        raise KeyError(f"unknown project '{project}'")
    return ProjectMemory(cfg.paths.home / "memory", project).read()


def write_project_memory(project: str, content: str) -> dict:
    """Overwrite a project's memory spine (the user curates it in the UI)."""
    cfg = load()
    if project not in cfg.projects:
        raise KeyError(f"unknown project '{project}'")
    base = cfg.paths.home / "memory"
    base.mkdir(parents=True, exist_ok=True)
    path = base / f"{project}.md"
    text = content if content.endswith("\n") else content + "\n"
    path.write_text(text[:20000], encoding="utf-8")
    return {"project": project, "memory": ProjectMemory(base, project).read()}


# ---- model registry (secret-safe view of litellm.yaml) --------------------

def list_models() -> list[dict]:
    path = CONFIG_DIR / "litellm.yaml"
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    fallbacks = {}
    for entry in (data.get("router_settings", {}) or {}).get("fallbacks", []):
        fallbacks.update(entry)
    models = []
    for m in data.get("model_list", []):
        params = m.get("litellm_params", {}) or {}
        # NEVER surface api_key values — only whether the env var is set.
        key_ref = params.get("api_key", "")
        env_name = key_ref.split("/", 1)[1] if key_ref.startswith("os.environ/") else ""
        models.append({
            "alias": m.get("model_name", ""),
            "model": params.get("model", ""),
            "api_base": params.get("api_base", ""),
            "key_env": env_name,
            "key_set": bool(os.environ.get(env_name, "")) if env_name else None,
            "fallbacks": fallbacks.get(m.get("model_name", ""), []),
        })
    return models


# ---- per-task file attachments -------------------------------------------

def task_attachment_dir(task_id: str) -> Path:
    cfg = load()
    d = cfg.paths.home / "attachments" / task_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def add_attachment(task_id: str, filename: str, data: bytes) -> dict:
    """Persist an uploaded file for a task (the 'add files' option in New Task).

    Attachments are read back by the engine and handed to the leader/worker as
    context, so the user can give the leader reference material without writing
    any code themselves.
    """
    d = task_attachment_dir(task_id)
    safe = "".join(c for c in filename if c.isalnum() or c in "._- ")
    if not safe:
        safe = "file"
    target = d / safe
    target.write_bytes(data)
    return {"task_id": task_id, "filename": safe, "bytes": len(data)}


def task_attachments(task_id: str) -> list[dict]:
    d = task_attachment_dir(task_id)
    out = []
    for f in sorted(d.iterdir()):
        if f.is_file():
            out.append({"filename": f.name, "bytes": f.stat().st_size,
                        "path": f.name})
    return out


def read_attachment_context(task_id: str, max_chars: int = 12000) -> str:
    """Concatenate attachment text (best-effort) for leader/worker context."""
    d = task_attachment_dir(task_id)
    parts = []
    for f in sorted(d.iterdir()):
        if not f.is_file():
            continue
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        parts.append(f"=== attached file: {f.name} ===\n{text[:max_chars]}")
    return "\n\n".join(parts)


# ---- per-task leader session summary --------------------------------------

def task_summary(task_id: str) -> dict | None:
    """Return the leader's live session summary markdown for a task, if present.

    The runner appends to this file at every stage (see loopeng.loop). It is
    deleted automatically when the task is cleared, so its presence tracks the
    task's lifecycle exactly.
    """
    cfg = load()
    p = cfg.paths.home / "assistant" / "task_summaries" / f"{task_id}.md"
    if not p.exists():
        return None
    return {"task_id": task_id, "path": str(p), "markdown": p.read_text(encoding="utf-8")}


# ---- traces / logs --------------------------------------------------------

def recent_log_lines(limit: int = 200) -> list[dict]:
    import json
    cfg = load()
    logs = cfg.paths.logs
    if not logs.exists():
        return []
    files = sorted(logs.glob("*.jsonl"))
    if not files:
        return []
    lines: list[dict] = []
    # read tail of the most recent file
    latest = files[-1]
    try:
        raw = latest.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    for ln in raw[-limit:]:
        try:
            lines.append(json.loads(ln))
        except ValueError:
            pass
    return lines


# ---- live task view (item 3) ----------------------------------------------

def task_live(task_id: str) -> dict | None:
    """Everything the task detail panel needs to render a LIVE picture.

    Assembles, for one task:
      * the ordered pipeline flow with each stage marked done/active/pending,
      * which agent is working right now and what it is thinking,
      * every command executed in this task's loop (from the trace log),
      * a mind map (nodes + edges) of leader -> subtasks/agents -> artifacts.

    Read-only: it derives from the task row plus the trace log, so opening the
    panel can never perturb a running task.
    """
    store = _store()
    t = store.get(task_id)
    if not t:
        return None
    cfg = load()

    # --- trace events belonging to this task -------------------------------
    events: list[dict] = []
    try:
        for f in sorted(cfg.paths.logs.glob("*.jsonl"))[-3:]:
            for ln in f.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    ev = json.loads(ln)
                except ValueError:
                    continue
                if ev.get("task") == task_id:
                    events.append(ev)
    except Exception:
        pass
    events = events[-500:]

    commands = [
        {"ts": e.get("ts"), "command": e.get("command") or e.get("cmd"),
         "exit_code": e.get("exit_code"), "event": e.get("event")}
        for e in events
        if e.get("command") or e.get("cmd")
        or e.get("event") in ("verify.run", "repo.git", "security.scan")
    ][-100:]

    thinking_log = [
        {"ts": e.get("ts"), "agent": e.get("agent", ""),
         "thinking": e.get("thinking", "")}
        for e in events if e.get("event") == "task.thinking"
    ][-50:]

    activity_log = [
        {"ts": e.get("ts"), "activity": e.get("activity", "")}
        for e in events if e.get("event") == "task.activity"
    ][-100:]

    # --- pipeline flow -----------------------------------------------------
    order = [s for s, _a, _l in PIPELINE_STAGES]
    current = t.stage or t.status
    try:
        idx = order.index(current)
    except ValueError:
        idx = -1
    flow = []
    for i, (stage, agent, label) in enumerate(PIPELINE_STAGES):
        if t.status == "published":
            state = "done"
        elif idx < 0:
            state = "pending"
        elif i < idx:
            state = "done"
        elif i == idx:
            state = "active"
        else:
            state = "pending"
        flow.append({"stage": stage, "agent": agent, "label": label,
                     "state": state})

    # --- plan / subtasks ---------------------------------------------------
    subtasks: list[dict] = []
    try:
        pp = cfg.paths.home / "plan_pending" / f"{task_id}.json"
        if pp.exists():
            data = json.loads(pp.read_text(encoding="utf-8"))
            subtasks = [{"id": s.get("id", ""), "title": s.get("title", "")}
                        for s in data.get("subtasks", [])]
    except Exception:
        pass

    project = None
    try:
        project = cfg.project(t.project_id)
    except Exception:
        pass
    leader_model = getattr(project, "leader", "leader")
    worker_model = getattr(project, "worker", "worker")

    # --- mind map ----------------------------------------------------------
    nodes = [
        {"id": "task", "label": f"Task {t.display_id}", "kind": "task",
         "detail": t.description[:200]},
        {"id": "leader", "label": f"Leader\n{leader_model}", "kind": "leader",
         "detail": t.thinking[:300] if t.agent == "leader" else "",
         "active": t.agent == "leader"},
    ]
    edges = [{"from": "task", "to": "leader", "label": "assigned to"}]
    for i, s in enumerate(subtasks):
        nid = f"sub{i}"
        nodes.append({"id": nid, "label": s["title"][:60], "kind": "subtask",
                      "detail": s["id"], "active": t.agent == "worker"})
        edges.append({"from": "leader", "to": nid, "label": "delegates"})
        nodes.append({"id": f"w{i}", "label": f"Worker\n{worker_model}",
                      "kind": "worker", "active": t.agent == "worker"})
        edges.append({"from": nid, "to": f"w{i}", "label": "built by"})
    for kind, label in (("verify", "Verification"), ("security", "Security"),
                        ("human", "Your approval")):
        nodes.append({"id": kind, "label": label, "kind": kind,
                      "active": t.agent == kind})
        edges.append({"from": "leader", "to": kind, "label": "gate"})

    outputs = task_outputs(task_id) or {}
    for i, f in enumerate(outputs.get("files", [])[:20]):
        nodes.append({"id": f"f{i}", "label": f["path"], "kind": "artifact"})
        edges.append({"from": "verify", "to": f"f{i}", "label": "produced"})

    return {
        "task": _task_dict(t),
        "flow": flow,
        "current_stage": current,
        "current_agent": t.agent,
        "current_label": STAGE_LABEL.get(current, current),
        "thinking": t.thinking,
        "question": t.question,
        "leader_model": leader_model,
        "worker_model": worker_model,
        "subtasks": subtasks,
        "commands": commands,
        "thinking_log": thinking_log,
        "activity_log": activity_log,
        "mind_map": {"nodes": nodes, "edges": edges},
        "event_count": len(events),
    }


# ---- outputs (published greenfield artifacts) -----------------------------

def task_outputs(task_id: str) -> dict | None:
    cfg = load()
    t = _store().get(task_id)
    if not t:
        return None
    base = cfg.paths.outputs / t.project_id / t.id
    files = []
    if base.exists():
        for p in sorted(base.rglob("*")):
            if p.is_file():
                rel = p.relative_to(base).as_posix()
                try:
                    size = p.stat().st_size
                except OSError:
                    size = 0
                files.append({"path": rel, "size": size})
    return {"task_id": t.id, "project_id": t.project_id,
            "dir": str(base), "exists": base.exists(), "files": files}


def read_output_file(task_id: str, rel: str) -> str | None:
    cfg = load()
    t = _store().get(task_id)
    if not t:
        return None
    base = (cfg.paths.outputs / t.project_id / t.id).resolve()
    target = (base / rel).resolve()
    # Path-traversal guard: target must stay within the task's output dir.
    if os.path.commonpath([str(base), str(target)]) != str(base):
        raise ValueError("path traversal rejected")
    if not target.is_file():
        return None
    if target.stat().st_size > 1_000_000:
        return "(file too large to preview)"
    return target.read_text(encoding="utf-8", errors="replace")


def preview_info(task_id: str) -> dict | None:
    """Can this task's output be previewed in the browser, and how (item 2).

    The user should never have to go find the artifact and run it themselves.
    Static web deliverables are served directly by the console at
    `/preview/{task_id}/...`; anything else reports why it cannot be, so the
    UI can show an honest message instead of a dead button.
    """
    out = task_outputs(task_id)
    if not out:
        return None
    files = [f["path"] for f in out.get("files", [])]
    if not out.get("exists") or not files:
        return {"task_id": task_id, "previewable": False,
                "reason": "No output files were produced for this task.",
                "files": []}
    entry = next((f for f in ("index.html", "public/index.html",
                              "dist/index.html", "src/index.html")
                  if f in files), None)
    if entry is None:
        entry = next((f for f in files if f.endswith(".html")), None)
    if entry:
        return {"task_id": task_id, "previewable": True, "kind": "web",
                "entry": entry, "url": f"/preview/{task_id}/{entry}",
                "dir": out["dir"], "files": files}
    return {"task_id": task_id, "previewable": False, "kind": "files",
            "reason": ("No HTML entry point — this deliverable isn't a web "
                       "page, so it can't render in the browser. Browse the "
                       "files below or open the folder."),
            "dir": out["dir"], "files": files}


def preview_file(task_id: str, rel: str) -> tuple[bytes, str] | None:
    """Raw bytes + content type for the preview server (item 2).

    Deliberately byte-oriented rather than reusing `read_output_file`, which
    decodes as text — a preview must serve images, fonts and other binaries
    intact. Carries the same path-traversal guard.
    """
    import mimetypes
    cfg = load()
    t = _store().get(task_id)
    if not t:
        return None
    base = (cfg.paths.outputs / t.project_id / t.id).resolve()
    target = (base / rel).resolve()
    try:
        if os.path.commonpath([str(base), str(target)]) != str(base):
            raise ValueError("path traversal rejected")
    except ValueError:
        raise ValueError("path traversal rejected")
    if not target.is_file():
        return None
    ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    return target.read_bytes(), ctype


# ---- providers (the full multi-vendor registry) --------------------------

def list_providers() -> list[dict]:
    from loopeng.providers import provider_status
    return provider_status()


def _env_local_path() -> Path:
    """Where provider keys are persisted. Default: `<repo root>/.env.local`
    (git-ignored). Overridable with LOOPER_ENV_LOCAL for containerized
    deployments or test isolation."""
    override = os.environ.get("LOOPER_ENV_LOCAL", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return Path(__file__).resolve().parent.parent / ".env.local"


def set_provider_key(provider_id: str, key: str) -> dict:
    """Persist a provider API key and make it live without a restart.

    Writes `PROVIDER_ENV_VAR=<key>` to `.env.local` (create if absent) and
    sets the variable in this process's env so the LiteLLM gateway picks it
    up immediately. The key value is never returned — only a masked echo.
    """
    from loopeng.providers import get_provider
    p = get_provider(provider_id)
    if p is None:
        raise KeyError(f"unknown provider '{provider_id}'")
    if not p.env_key:
        raise ValueError(f"provider '{provider_id}' has no API-key env slot")
    key = (key or "").strip()
    if not key:
        raise ValueError("key cannot be empty")

    env_local = _env_local_path()
    lines = env_local.read_text(encoding="utf-8").splitlines() \
        if env_local.exists() else []
    target = f"{p.env_key}={key}"
    idx = next((i for i, ln in enumerate(lines)
                if ln.strip().startswith(p.env_key + "=")), None)
    if idx is not None:
        lines[idx] = target
    else:
        lines.append(target)
    env_local.parent.mkdir(parents=True, exist_ok=True)
    env_local.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Live immediately: no restart, no reload needed.
    os.environ[p.env_key] = key

    masked = f"{key[:3]}...****" if len(key) > 3 else "****"
    return {"ok": True, "provider": provider_id,
            "env_var": p.env_key, "masked": masked,
            "persisted_to": str(env_local)}


def assistant_models() -> dict:
    """The assistant leader + worker presets, for the chat/model pickers."""
    from loopeng.providers import (
        ASSISTANT_LEADER_ALIAS, ASSISTANT_LEADER_MODEL,
        DEFAULT_WORKER_ALIAS, DEFAULT_WORKER_MODEL, MODEL_PRESETS,
    )
    return {
        "assistant_leader": {"alias": ASSISTANT_LEADER_ALIAS,
                             "model": ASSISTANT_LEADER_MODEL},
        "default_worker": {"alias": DEFAULT_WORKER_ALIAS,
                           "model": DEFAULT_WORKER_MODEL},
        "presets": {k: {"provider": v[0], "model": v[1]}
                    for k, v in MODEL_PRESETS.items()},
    }


# ---- assistant chatbox ----------------------------------------------------

def assistant_history() -> list[dict]:
    from .chat import list_history
    return list_history()


def assistant_clear() -> dict:
    from .chat import clear_history
    clear_history()
    return {"cleared": True}


async def assistant_chat(message: str, model: str) -> dict:
    from .chat import chat as _chat
    try:
        reply = await _chat(message, model=model)
    except RuntimeError as exc:
        # Model/gateway unreachable (usually: no API key). Clean error to UI.
        raise ValueError(f"assistant unavailable: {exc}")
    return {"reply": reply, "model": model}


async def assistant_upload(filename: str, data: bytes) -> dict:
    """Ingest an uploaded document's bytes into the memory backbone."""
    from .chat import extract_text
    from loopeng.membackbone import MemoryBackbone
    from loopeng.config import load as _load
    cfg = _load()
    text = extract_text(filename, data)
    mb = MemoryBackbone(cfg.paths.home)
    chunks = mb.add_document(text, source=filename)
    return {"filename": filename, "chars": len(text),
            "chunks_stored": chunks, "backend": mb.backend}


# ---- memory backbone + graph ---------------------------------------------

def memory_status() -> dict:
    from loopeng.membackbone import MemoryBackbone
    from loopeng.config import load as _load
    cfg = _load()
    return MemoryBackbone(cfg.paths.home).status()


def memory_graph() -> dict:
    from loopeng.membackbone import MemoryBackbone
    from loopeng.config import load as _load
    cfg = _load()
    # Full platform graph (assistant + projects + tasks + models + memory) for
    # the graphify view. Falls back to the memory-only graph on any error.
    try:
        return MemoryBackbone(cfg.paths.home).platform_graph()
    except Exception:  # noqa: BLE001
        return MemoryBackbone(cfg.paths.home).graph()


# ---- knowledge graph / the platform "brain" (item 9) ----------------------

def knowledge_graph() -> dict:
    """Whole-platform typed graph: projects, tasks, deps, agents, memory."""
    from loopeng import knowledge
    return knowledge.build(load(), _store()).to_dict()


def knowledge_neighborhood(node_id: str, depth: int = 1) -> dict:
    from loopeng import knowledge
    return knowledge.build(load(), _store()).neighborhood(node_id, depth)


def knowledge_search(query: str, limit: int = 30) -> list[dict]:
    from loopeng import knowledge
    return knowledge.build(load(), _store()).search(query, limit)


def knowledge_stats() -> dict:
    from loopeng import knowledge
    return knowledge.build(load(), _store()).stats()


def overview(since: float | None = None, until: float | None = None) -> dict:
    """Dashboard rollup, optionally restricted to a [since, until] window
    (by task creation time). Returns both raw per-status counts and the
    grouped tiles the dashboard shows, each with the matching task ids so a
    tile can be clicked to drill into exactly those tasks."""
    cfg = load()
    tasks = _store().all()
    if since is not None:
        tasks = [t for t in tasks if (t.created_at or 0) >= since]
    if until is not None:
        tasks = [t for t in tasks if (t.created_at or 0) <= until]

    raw: dict[str, int] = {}
    for t in tasks:
        raw[t.status] = raw.get(t.status, 0) + 1

    waiting_states = {"pending", "awaiting_approval", "approved", "needs_input"}
    inflight_states = {"checkout", "planning", "working", "verifying",
                       "securing", "reviewing", "publishing"}
    groups = {
        "total": [t.id for t in tasks],
        "published": [t.id for t in tasks if t.status == "published"],
        "waiting": [t.id for t in tasks if t.status in waiting_states],
        "in_flight": [t.id for t in tasks if t.status in inflight_states],
        "failed": [t.id for t in tasks if t.status in ("failed", "blocked")],
        # Tasks parked on a question from the leader — the user's attention is
        # required. Surfaced as its own tile so it can never hide inside
        # "waiting" (item 5).
        "needs_input": [t.id for t in tasks if t.status == "needs_input"],
    }
    grouped = {k: len(v) for k, v in groups.items()}
    return {
        "counts": raw,
        "grouped": grouped,
        "group_ids": groups,
        "total": len(tasks),
        "projects": len(cfg.projects),
        "since": since,
        "until": until,
        "generated_at": time.time(),
    }
