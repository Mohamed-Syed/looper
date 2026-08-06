"""Worker agent — provider-agnostic code generator.

The worker model is whatever alias the project config names (typically a free
open-source coder). Workers emit complete files as fenced blocks; the harness
writes them. Workers never execute anything.
"""

from __future__ import annotations

from ..gateway import Gateway
from ..observability import trace

WORKER_SYSTEM = """You are a coding worker agent in an automated pipeline.
Target platform is Linux. Output complete files only, using exactly this
format for every file (one block per file, path relative to the project root):

```file:path/to/file.ext
<full file content>
```

Rules:
- Emit the FULL content of every file you create or change — no diffs,
  no placeholders, no "rest unchanged".
- No prose outside file blocks except a one-line summary at the end.
- Clean, working code: correct imports, no TODOs, no dead code.
- Never include secrets, credentials or telemetry.
- RESEARCH FIRST — write the least code possible. If the existing codebase is
  provided, reuse what is already there: call existing helpers instead of
  re-implementing them, follow the conventions already in the files, and make
  the smallest change that satisfies the subtask. Do not rewrite a whole file
  for a small change, and do not add a dependency for something the project
  already has."""


class Worker:
    def __init__(self, gateway: Gateway, model: str, max_tokens: int = 8000):
        # 8000: DeepSeek V4 caps output at 8192 tokens — a higher max_tokens
        # is rejected by the gateway (code files are written incrementally).
        self._gw = gateway
        self._model = model
        self._max_tokens = max_tokens

    async def generate(self, instructions: str, context: str = "",
                       feedback: str = "") -> str:
        parts = [instructions]
        if context:
            parts.append(f"\nShared conventions / project context:\n{context}")
        if feedback:
            parts.append(
                "\nYour previous output failed the checks below. Re-emit corrected"
                f" full files (and any new files needed) to fix this:\n{feedback}")
        reply = await self._gw.complete(
            self._model, WORKER_SYSTEM, "\n".join(parts),
            max_tokens=self._max_tokens, temperature=0.2)
        trace("worker.generate", model=self._model, chars=len(reply))
        return reply
