"""Verification engine — 'done' is a claim until the harness confirms it.

Runs the task's verification commands inside the workspace and reports combined
pass/fail with full output, which the loop feeds back to workers on failure.
"""

from __future__ import annotations

import sys
from pathlib import Path

from ..models import StepResult
from . import executor


async def run_verification(ws: Path, commands: list[str],
                           timeout: int = 600) -> StepResult:
    if not commands:
        # Sensible default gate: any Python must at least compile. Use the
        # running interpreter (not a hardcoded `python3`) so the default
        # resolves correctly on any OS. -x excludes vendored/artifact trees
        # (a stray Python/ stdlib copy must not fail the gate on syntax the
        # running interpreter can't compile); real project code still must.
        if any(ws.rglob("*.py")):
            commands = [
                f"{sys.executable} -m compileall -q -x "
                "\"Python|python|site-packages|node_modules|__pycache__|build|dist\" ."]
        else:
            return StepResult(True, "[no verification commands configured]")

    outputs, ok = [], True
    for cmd in commands:
        r = await executor.run(cmd, ws, timeout)
        outputs.append(r.output)
        if not r.ok:
            ok = False
    return StepResult(ok, "\n\n".join(outputs))
