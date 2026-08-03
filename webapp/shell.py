"""Controlled shell access for dependency setup (item 7).

The user asked for the platform to be able to install dependencies and do
environment setup on their Windows machine "with my approval". Shell execution
driven by an LLM is the single most dangerous capability in this codebase, so
this module is built to be boring and refuseful by default.

Threat model — why the gates below exist
----------------------------------------
The models that would drive this read task descriptions, project memory and
uploaded documents. All three are attacker-influenceable if the platform ever
processes untrusted content. Without constraints, "install the deps for this
project" is a remote-code-execution primitive pointed at the user's work
laptop. So:

1. **OFF by default.** Nothing runs unless `LOOP_SHELL_ENABLED=1`.
2. **Allowlist.** Only known package/dependency managers, matched against a
   strict regex on the WHOLE command. Anything else is refused outright — not
   escalated, refused.
3. **Per-command approval for everything else.** A non-allowlisted command
   becomes a pending REQUEST the user approves in the UI. The agent cannot
   approve its own request.
4. **No shell metacharacters, ever.** `;` `&&` `|` backticks `$(` `>` and
   friends are rejected before parsing, so an allowlisted prefix can't smuggle
   a second command.
5. **Everything is audited** to `shell_audit.jsonl`, including refusals.

This is deliberately narrower than "give the platform PowerShell". It covers
the stated need (install dependencies, set up environment) and refuses the
open-ended remainder.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

from loopeng.config import load

# Characters that allow one command to become several. Rejected outright: an
# allowlist is meaningless if `pip install x && rm -rf /` slips through.
_FORBIDDEN = re.compile(r"[;&|`$><\n\r]|\$\(|\|\|")

# Allowlisted dependency/setup commands. Anchored on both ends and matched
# against the entire command string.
_ALLOWLIST: list[tuple[str, str]] = [
    (r"pip(3)? install( --upgrade)?( -r [\w./\\-]+| [\w.\[\]=<>~-]+)+",
     "install Python packages"),
    (r"python(3)? -m pip install( --upgrade)?( -r [\w./\\-]+| [\w.\[\]=<>~-]+)+",
     "install Python packages"),
    (r"npm (install|ci)( [\w@./-]+)*", "install Node packages"),
    (r"pnpm (install|add)( [\w@./-]+)*", "install Node packages"),
    (r"yarn (install|add)( [\w@./-]+)*", "install Node packages"),
    (r"uv (pip install|tool install|sync|venv)( [\w@./\\=<>~.-]+)*",
     "uv package manager"),
    (r"winget install( --id)? [\w.+-]+( --silent| -e| --accept-package-agreements"
     r"| --accept-source-agreements)*", "install a Windows package"),
    (r"pip(3)? list", "list installed Python packages"),
    (r"npm ls( --depth=\d+)?", "list installed Node packages"),
    (r"python(3)? --version", "check Python version"),
    (r"node --version", "check Node version"),
    (r"git --version", "check git version"),
]
_COMPILED = [(re.compile(rf"^{p}$", re.IGNORECASE), why) for p, why in _ALLOWLIST]

MAX_SECONDS = 300


def enabled() -> bool:
    return os.environ.get("LOOP_SHELL_ENABLED", "").strip() in ("1", "true", "yes")


def _audit_path() -> Path:
    p = load().paths.home / "assistant"
    p.mkdir(parents=True, exist_ok=True)
    return p / "shell_audit.jsonl"


def _audit(**fields) -> None:
    try:
        with _audit_path().open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"ts": time.time(), **fields},
                                ensure_ascii=False) + "\n")
    except Exception:
        pass


def read_audit(limit: int = 100) -> list[dict]:
    p = _audit_path()
    if not p.exists():
        return []
    out = []
    for ln in p.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]:
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    return out


def classify(command: str) -> dict:
    """Decide what would happen to `command` WITHOUT running it."""
    cmd = (command or "").strip()
    if not cmd:
        return {"decision": "refused", "reason": "empty command"}
    if len(cmd) > 500:
        return {"decision": "refused", "reason": "command too long"}
    if _FORBIDDEN.search(cmd):
        return {"decision": "refused",
                "reason": ("contains shell metacharacters (; & | ` $ > <) — "
                           "chained commands are never allowed")}
    for rx, why in _COMPILED:
        if rx.match(cmd):
            return {"decision": "allowlisted", "reason": why}
    return {"decision": "needs_approval",
            "reason": "not on the dependency-setup allowlist"}


# ---- pending approval queue ----------------------------------------------

_PENDING: dict[str, dict] = {}


def request(command: str, reason: str = "", cwd: str = "") -> dict:
    """Queue a non-allowlisted command for explicit user approval."""
    cid = uuid.uuid4().hex[:12]
    verdict = classify(command)
    entry = {"id": cid, "command": command, "reason": reason, "cwd": cwd,
             "requested_at": time.time(), "status": "pending",
             "classification": verdict}
    _PENDING[cid] = entry
    _audit(event="shell.request", id=cid, command=command,
           classification=verdict["decision"])
    return entry


def pending() -> list[dict]:
    return [e for e in _PENDING.values() if e["status"] == "pending"]


def deny(request_id: str) -> dict:
    e = _PENDING.get(request_id)
    if not e:
        raise KeyError(f"no request {request_id}")
    e["status"] = "denied"
    _audit(event="shell.denied", id=request_id, command=e["command"])
    return e


def approve_and_run(request_id: str) -> dict:
    """Run a queued command after the USER approved it in the UI.

    Only reachable from the human-facing endpoint; the CEO agent has no tool
    that calls this, by design.
    """
    e = _PENDING.get(request_id)
    if not e:
        raise KeyError(f"no request {request_id}")
    if e["status"] != "pending":
        raise ValueError(f"request {request_id} is already {e['status']}")
    e["status"] = "approved"
    result = _execute(e["command"], e.get("cwd") or "", approved=True)
    e["result"] = result
    return e


def run(command: str, cwd: str = "") -> dict:
    """Run a command if (and only if) it is allowlisted.

    Non-allowlisted commands are NOT executed — they come back as a pending
    approval request for the user.
    """
    if not enabled():
        return {"ok": False, "blocked": True,
                "error": ("Shell access is disabled. Set LOOP_SHELL_ENABLED=1 "
                          "and restart to enable dependency installation.")}
    verdict = classify(command)
    if verdict["decision"] == "refused":
        _audit(event="shell.refused", command=command, reason=verdict["reason"])
        return {"ok": False, "blocked": True, "error": verdict["reason"]}
    if verdict["decision"] == "needs_approval":
        req = request(command, verdict["reason"], cwd)
        return {"ok": False, "blocked": True, "needs_approval": True,
                "request_id": req["id"],
                "error": ("This command is not on the dependency-setup "
                          "allowlist. It needs your explicit approval in the "
                          "UI before it can run.")}
    return _execute(command, cwd, approved=False)


def _execute(command: str, cwd: str, approved: bool) -> dict:
    if not enabled():
        return {"ok": False, "blocked": True, "error": "shell access disabled"}
    # Re-check metacharacters even on the approved path: the queued string
    # must not have been mutated between request and approval.
    if _FORBIDDEN.search(command):
        _audit(event="shell.refused", command=command, reason="metacharacters")
        return {"ok": False, "blocked": True,
                "error": "command contains shell metacharacters"}
    workdir = cwd or str(load().paths.home)
    started = time.time()
    try:
        # shell=False: the command is tokenised and executed directly, so the
        # OS shell never gets a chance to interpret anything.
        proc = subprocess.run(shlex.split(command), cwd=workdir,
                              capture_output=True, text=True,
                              timeout=MAX_SECONDS, shell=False)
        out = {"ok": proc.returncode == 0, "exit_code": proc.returncode,
               "stdout": proc.stdout[-8000:], "stderr": proc.stderr[-4000:],
               "command": command, "cwd": workdir,
               "seconds": round(time.time() - started, 2),
               "approved_by_user": approved}
    except subprocess.TimeoutExpired:
        out = {"ok": False, "error": f"timed out after {MAX_SECONDS}s",
               "command": command}
    except FileNotFoundError as exc:
        out = {"ok": False, "error": f"command not found: {exc}",
               "command": command}
    except Exception as exc:  # noqa: BLE001
        out = {"ok": False, "error": f"{type(exc).__name__}: {exc}",
               "command": command}
    _audit(event="shell.run", command=command, ok=out.get("ok"),
           exit_code=out.get("exit_code"), approved_by_user=approved)
    return out


def status() -> dict:
    return {
        "enabled": enabled(),
        "env_var": "LOOP_SHELL_ENABLED",
        "allowlist": [{"pattern": p, "purpose": why} for p, why in _ALLOWLIST],
        "pending_approvals": len(pending()),
        "max_seconds": MAX_SECONDS,
        "notes": ("Allowlisted dependency commands run unattended. Everything "
                  "else requires explicit per-command approval in the UI. "
                  "Shell metacharacters are always refused."),
    }
