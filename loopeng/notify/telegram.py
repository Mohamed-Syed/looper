"""Telegram bot notifier — free, instant phone push, no infrastructure.

Setup: create a bot via @BotFather -> get TELEGRAM_BOT_TOKEN; message the bot
once, then read your chat id (e.g. via getUpdates) -> TELEGRAM_CHAT_ID.
"""

from __future__ import annotations

import httpx

from ..models import Milestone
from ..observability import trace
from .base import Notifier, format_message
from .console import ConsoleNotifier


class TelegramNotifier(Notifier):
    def __init__(self, bot_token: str, chat_id: str):
        self._token = bot_token
        self._chat_id = chat_id
        self._client = httpx.AsyncClient(timeout=15)
        self._fallback = ConsoleNotifier()

    async def send(self, milestone: Milestone, project: str, task_id: str,
                   description: str, detail: str = "") -> None:
        title, body = format_message(milestone, project, task_id, description, detail)
        text = f"*{title}*\n{body}"
        try:
            resp = await self._client.post(
                f"https://api.telegram.org/bot{self._token}/sendMessage",
                json={"chat_id": self._chat_id, "text": text,
                      "parse_mode": "Markdown"},
            )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            trace("notify.telegram_error", error=f"{type(exc).__name__}: {exc}")
            # Never lose a milestone: fall back to console.
            await self._fallback.send(milestone, project, task_id, description, detail)

    async def aclose(self) -> None:
        await self._client.aclose()
