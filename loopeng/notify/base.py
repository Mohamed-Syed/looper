"""Notifier interface + shared message formatting."""

from __future__ import annotations

from abc import ABC, abstractmethod

from ..models import Milestone

# Human-friendly title + emoji per milestone.
_TITLES = {
    Milestone.TASK_COMPLETED: ("✅", "Task completed"),
    Milestone.READY_FOR_REVIEW: ("👀", "Code ready for review"),
    Milestone.READY_TO_PUBLISH: ("✋", "Ready to publish — your approval needed"),
    Milestone.BUILD_FAILED: ("❌", "Build failed"),
    Milestone.NEEDS_ATTENTION: ("⚠️", "Agent requires your attention"),
}


def format_message(milestone: Milestone, project: str, task_id: str,
                   description: str, detail: str = "") -> tuple[str, str]:
    """Return (title, body) for a milestone notification."""
    emoji, title = _TITLES.get(milestone, ("•", milestone.value))
    full_title = f"{emoji} {title}"
    body_lines = [
        f"Project: {project}",
        f"Task {task_id}: {description[:120]}",
    ]
    if detail:
        body_lines.append("")
        body_lines.append(detail[:400])
    return full_title, "\n".join(body_lines)


class Notifier(ABC):
    @abstractmethod
    async def send(self, milestone: Milestone, project: str, task_id: str,
                   description: str, detail: str = "") -> None:
        ...

    async def aclose(self) -> None:
        return None
