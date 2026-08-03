"""Tool executor — runs shell commands confined to a task workspace.

Commands originate only from the harness (verification/scan commands from task
specs or config), never from model output. Each run gets a timeout, a scrubbed
environment and truncated output capture.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path

from ..models import StepResult

_MAX_OUTPUT = 20_000  # chars kept per command
_DEFAULT_TIMEOUT = 600


def _clean_env() -> dict[str, str]:
    keep = {"PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "PYTHONUNBUFFERED",
            "VIRTUAL_ENV", "USER", "SHELL", "TERM", "SYSTEMROOT"}
    env = {k: v for k, v in os.environ.items() if k in keep}

    # Commands run with cwd = the task workspace. A RELATIVE PATH entry would
    # then resolve against the workspace and pick up the wrong (or missing)
    # tool — drop non-absolute entries. Pin the harness's own interpreter dir to
    # the front so `python`/`pip` in verify commands are predictable.
    sep = os.pathsep
    entries = [p for p in env.get("PATH", "").split(sep)
               if p and os.path.isabs(p)]
    py_dir = os.path.dirname(sys.executable)
    if py_dir and py_dir not in entries:
        entries.insert(0, py_dir)
    env["PATH"] = sep.join(entries)
    return env


async def run(command: str, workspace: Path,
              timeout: int = _DEFAULT_TIMEOUT) -> StepResult:
    env = _clean_env()
    try:
        proc = await asyncio.create_subprocess_shell(
            command,
            cwd=str(workspace),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            stdin=asyncio.subprocess.DEVNULL,
        )
    except NotImplementedError:
        # Windows SelectorEventLoop (e.g. uvicorn --reload) does not support
        # subprocesses on the event loop, so create_subprocess_shell raises a
        # bare NotImplementedError. Fall back to a thread-pooled
        # subprocess.run — same behavior, no event-loop dependency.
        try:
            cp = await asyncio.to_thread(
                subprocess.run, command, shell=True, cwd=str(workspace),
                env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                timeout=timeout)
        except subprocess.TimeoutExpired:
            return StepResult(False, f"$ {command}\n[timed out after {timeout}s]")
        text = cp.stdout.decode("utf-8", errors="replace") if cp.stdout else ""
        if len(text) > _MAX_OUTPUT:
            text = text[:_MAX_OUTPUT] + "\n[output truncated]"
        return StepResult(cp.returncode == 0,
                          f"$ {command}\n[exit {cp.returncode}]\n{text}")

    try:
        raw, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return StepResult(False, f"$ {command}\n[timed out after {timeout}s]")
    text = raw.decode("utf-8", errors="replace")
    if len(text) > _MAX_OUTPUT:
        text = text[:_MAX_OUTPUT] + "\n[output truncated]"
    return StepResult(proc.returncode == 0,
                      f"$ {command}\n[exit {proc.returncode}]\n{text}")
