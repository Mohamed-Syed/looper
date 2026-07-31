"""Project memory — the REMEMBER step of the outer engine.

A durable, per-project notes file the leader reads at PLAN time and the loop
appends to when a task reaches a terminal state. This is the loop-engineering
"memory spine": what was built, what was tried, what failed — so the engine
improves across tasks instead of planning each one cold.

Bounded in size so it never grows unbounded or blows the model's context.
"""

from __future__ import annotations

import time
from pathlib import Path


class ProjectMemory:
    def __init__(self, base_dir: Path, project_id: str,
                 max_entries: int = 40, max_chars: int = 8000):
        self._dir = base_dir
        self._path = base_dir / f"{project_id}.md"
        self._max_entries = max_entries
        self._max_chars = max_chars

    def read(self) -> str:
        """Recent memory for injection into the leader's PLAN prompt."""
        if not self._path.exists():
            return ""
        text = self._path.read_text(encoding="utf-8", errors="replace")
        return text[-self._max_chars:]

    def append(self, task_id: str, status: str, description: str,
               outcome: str = "") -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H:%M")
        summary = (outcome or "").strip().splitlines()
        head = summary[0][:140] if summary else ""
        entry = f"- {stamp} [{status}] {task_id}: {description[:100]} — {head}"

        existing = []
        if self._path.exists():
            existing = self._path.read_text(
                encoding="utf-8", errors="replace").splitlines()
        # Keep a titled file with the newest entries, capped.
        body = [ln for ln in existing if ln.startswith("- ")]
        body.append(entry)
        body = body[-self._max_entries:]
        content = "# Project memory (most recent last)\n\n" + "\n".join(body) + "\n"
        self._path.write_text(content, encoding="utf-8")
