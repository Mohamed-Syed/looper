"""Service layer — read/write helpers the API exposes.

Thin functions over the loopeng core (config, Store, memory, litellm registry).
Keeps `api.py` declarative and makes each capability independently testable.
Everything here is provider-agnostic and secret-safe: model API keys are read
from the environment by the gateway, never surfaced through these endpoints.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import yaml

from loopeng.config import CONFIG_DIR, load
from loopeng.loop import approve_task as _approve_task_core
from loopeng.loop import reject_task as _reject_task_core
from loopeng.memory import ProjectMemory
from loopeng.models import PAUSED_STATES, TERMINAL_STATES, Task
from loopeng.state import Store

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
        "project_id": t.project_id,
        "description": t.description,
        "verify_commands": t.verify_commands,
        "status": t.status,
        "attempts": t.attempts,
        "result": t.result,
        "progress": progress,
        "created_at": t.created_at,
        "updated_at": t.updated_at,
        "terminal": t.status in TERMINAL_STATES,
        "paused": t.status in PAUSED_STATES,
        "awaiting_approval": t.status == "awaiting_approval",
        "plan_gate": t.status == "awaiting_approval"
        and t.result.startswith("[PLAN_GATE]"),
        "can_delete": t.status in TERMINAL_STATES or t.status == "pending",
        "can_rerun": t.status in TERMINAL_STATES,
    }


def list_tasks(project: str | None = None, status: str | None = None,
               limit: int = 200) -> list[dict]:
    tasks = _store().all()
    if project:
        tasks = [t for t in tasks if t.project_id == project]
    if status:
        tasks = [t for t in tasks if t.status == status]
    return [_task_dict(t) for t in tasks[:limit]]


def get_task(task_id: str) -> dict | None:
    t = _store().get(task_id)
    return _task_dict(t) if t else None


def counts() -> dict:
    return _store().counts()


def submit_task(project: str, description: str,
                verify: list[str] | None = None) -> dict:
    cfg = load()
    if project not in cfg.projects:
        raise KeyError(f"unknown project '{project}'")
    if not description or not description.strip():
        raise ValueError("description is required")
    store = _store()
    task = Task(description=description.strip(), project_id=project,
                verify_commands=[v for v in (verify or []) if v.strip()])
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


def delete_task(task_id: str) -> dict:
    store = _store()
    t = store.get(task_id)
    if not t:
        raise KeyError(f"no task {task_id}")
    if not (t.status in TERMINAL_STATES or t.status == "pending"):
        raise ValueError(
            f"task {t.id} is '{t.status}' (in-flight) — cannot delete now")
    store.delete(task_id)
    return {"deleted": task_id}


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


def reject_task(task_id: str, reason: str = "") -> dict:
    store = _store()
    t = _reject_task_core(store, task_id, reason)
    return _task_dict(t)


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

    waiting_states = {"pending", "awaiting_approval", "approved"}
    inflight_states = {"checkout", "planning", "working", "verifying",
                       "securing", "reviewing", "publishing"}
    groups = {
        "total": [t.id for t in tasks],
        "published": [t.id for t in tasks if t.status == "published"],
        "waiting": [t.id for t in tasks if t.status in waiting_states],
        "in_flight": [t.id for t in tasks if t.status in inflight_states],
        "failed": [t.id for t in tasks if t.status in ("failed", "blocked")],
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
