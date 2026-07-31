"""ntfy notifier — free, open-source, self-hostable push notifications.

Use the public server (https://ntfy.sh) or self-host. Publishing is an HTTP
POST to a topic; subscribe on your phone via the ntfy app to the same topic.
"""

from __future__ import annotations

import httpx

from ..models import Milestone
from ..observability import trace
from .base import Notifier, format_message
from .console import ConsoleNotifier

# ntfy priority per milestone (5 = max/urgent).
_PRIORITY = {
    Milestone.NEEDS_ATTENTION: "5",
    Milestone.BUILD_FAILED: "4",
    Milestone.READY_TO_PUBLISH: "4",
    Milestone.READY_FOR_REVIEW: "3",
    Milestone.TASK_COMPLETED: "3",
}


class NtfyNotifier(Notifier):
    def __init__(self, server: str, topic: str):
        self._url = f"{server.rstrip('/')}/{topic}"
        self._client = httpx.AsyncClient(timeout=15)
        self._fallback = ConsoleNotifier()

    async def send(self, milestone: Milestone, project: str, task_id: str,
                   description: str, detail: str = "") -> None:
        title, body = format_message(milestone, project, task_id, description, detail)
        try:
            resp = await self._client.post(
                self._url,
                content=body.encode("utf-8"),
                headers={
                    "Title": title.encode("ascii", "ignore").decode() or "Update",
                    "Priority": _PRIORITY.get(milestone, "3"),
                },
            )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            trace("notify.ntfy_error", error=f"{type(exc).__name__}: {exc}")
            await self._fallback.send(milestone, project, task_id, description, detail)

    async def aclose(self) -> None:
        await self._client.aclose()
