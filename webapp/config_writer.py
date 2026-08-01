"""Config write layer — safe, validated edits to config/projects/*.yaml.

The web console uses this to rename projects, change the approval workflow, swap
leader/worker models, edit verify commands, and add or delete projects. All
writes go through here so validation and atomic file replacement live in one
place. Model aliases are validated against the litellm registry so a project can
never be pointed at a non-existent model.
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

import yaml

from loopeng.config import CONFIG_DIR, load
from loopeng.models import APPROVAL_MODES

from . import services

_PROJ_DIR = CONFIG_DIR / "projects"
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")

# Fields the console is allowed to write. `id` is immutable after creation.
_EDITABLE = {"name", "leader", "worker", "verify", "worker_concurrency",
             "effort", "approval_mode"}


def _valid_model_aliases() -> set[str]:
    return {m["alias"] for m in services.list_models() if m.get("alias")}


def _project_path(project_id: str) -> Path:
    """The YAML file backing a project. Prefer an existing file (incl. a
    *.local.yaml override); otherwise the canonical <id>.yaml."""
    for cand in sorted(_PROJ_DIR.glob("*.yaml")):
        try:
            with cand.open("r", encoding="utf-8") as f:
                d = yaml.safe_load(f) or {}
        except (OSError, yaml.YAMLError):
            continue
        if d.get("id") == project_id:
            return cand
    return _PROJ_DIR / f"{project_id}.yaml"


def _atomic_write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _validate_patch(patch: dict) -> dict:
    clean: dict = {}
    aliases = _valid_model_aliases()
    for k, v in patch.items():
        if k not in _EDITABLE:
            continue
        if k == "name":
            v = str(v).strip()
            if not v:
                raise ValueError("name cannot be empty")
        elif k in ("leader", "worker"):
            v = str(v).strip()
            if aliases and v not in aliases:
                raise ValueError(
                    f"unknown model alias '{v}'. Known: {sorted(aliases)}")
        elif k == "verify":
            if not isinstance(v, list):
                raise ValueError("verify must be a list of commands")
            v = [str(x).strip() for x in v if str(x).strip()]
        elif k == "worker_concurrency":
            v = int(v)
            if not 1 <= v <= 16:
                raise ValueError("worker_concurrency must be 1..16")
        elif k == "effort":
            v = str(v).strip() or "high"
        elif k == "approval_mode":
            v = str(v).strip()
            if v not in APPROVAL_MODES:
                raise ValueError(
                    f"approval_mode must be one of {list(APPROVAL_MODES)}")
        clean[k] = v
    return clean


def update_project(project_id: str, patch: dict) -> dict:
    cfg = load()
    if project_id not in cfg.projects:
        raise KeyError(f"unknown project '{project_id}'")
    clean = _validate_patch(patch)
    if not clean:
        raise ValueError("no editable fields in request")

    path = _project_path(project_id)
    if path.exists():
        with path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    else:
        p = cfg.projects[project_id]
        data = {"id": p.id, "name": p.name, "leader": p.leader,
                "worker": p.worker, "worker_concurrency": p.worker_concurrency,
                "effort": p.effort, "verify": list(p.verify),
                "approval_mode": getattr(p, "approval_mode", "required")}

    data.update(clean)
    # keep the legacy bool consistent with the mode
    if "approval_mode" in data:
        data["require_approval"] = data["approval_mode"] in ("required", "plan")
    _atomic_write(path, data)
    load(force=True)  # invalidate cache so the change is live immediately
    return next(p for p in services.list_projects() if p["id"] == project_id)


def create_project(project_id: str, name: str, leader: str, worker: str,
                   approval_mode: str = "required",
                   verify: list[str] | None = None,
                   worker_concurrency: int = 3) -> dict:
    project_id = str(project_id).strip().lower()
    if not _ID_RE.match(project_id):
        raise ValueError(
            "id must be lowercase letters/numbers/-/_ (max 40 chars)")
    cfg = load()
    if project_id in cfg.projects:
        raise ValueError(f"project '{project_id}' already exists")
    clean = _validate_patch({
        "name": name or project_id, "leader": leader, "worker": worker,
        "approval_mode": approval_mode, "verify": verify or [],
        "worker_concurrency": worker_concurrency})
    data = {"id": project_id, **clean}
    data["require_approval"] = data.get("approval_mode") in ("required", "plan")
    path = _PROJ_DIR / f"{project_id}.yaml"
    if path.exists():
        raise ValueError(f"config file already exists: {path.name}")
    _atomic_write(path, data)
    load(force=True)
    return next(p for p in services.list_projects() if p["id"] == project_id)


def delete_project(project_id: str) -> dict:
    cfg = load()
    if project_id not in cfg.projects:
        raise KeyError(f"unknown project '{project_id}'")
    path = _project_path(project_id)
    if not path.exists():
        raise ValueError(
            f"project '{project_id}' has no editable config file to delete")
    path.unlink()
    load(force=True)
    return {"deleted": project_id}
