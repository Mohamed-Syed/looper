"""Console notifier — the zero-config default; also the safe fallback if a
remote notifier fails so a milestone is never silently lost.
"""

from __future__ import annotations

from ..models import Milestone
from ..observability import log
from .base import Notifier, format_message


class ConsoleNotifier(Notifier):
    async def send(self, milestone: Milestone, project: str, task_id: str,
                   description: str, detail: str = "") -> None:
        title, body = format_message(milestone, project, task_id, description, detail)
        log.info("NOTIFY %s | %s", title, body.replace("\n", " | "))
