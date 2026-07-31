"""Build the configured notifier; degrade safely to console."""

from __future__ import annotations

from ..config import NotifyCfg
from ..observability import log
from .base import Notifier
from .console import ConsoleNotifier


def build_notifier(cfg: NotifyCfg) -> Notifier:
    provider = (cfg.provider or "console").lower()

    if provider == "telegram":
        token = cfg.telegram.get("bot_token", "")
        chat_id = cfg.telegram.get("chat_id", "")
        if token and chat_id:
            from .telegram import TelegramNotifier
            return TelegramNotifier(token, chat_id)
        log.warning("telegram selected but token/chat_id missing — using console")

    elif provider == "ntfy":
        topic = cfg.ntfy.get("topic", "")
        if topic:
            from .ntfy import NtfyNotifier
            return NtfyNotifier(cfg.ntfy.get("server", "https://ntfy.sh"), topic)
        log.warning("ntfy selected but topic missing — using console")

    return ConsoleNotifier()
