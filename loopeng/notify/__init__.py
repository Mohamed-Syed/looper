"""Notifications — free milestone alerts (Telegram / ntfy / console).

The loop calls `notifier.send(milestone, ...)` on state transitions so the user
is pinged the moment work reaches a milestone and can assign the next task.
"""

from .base import Notifier
from .factory import build_notifier

__all__ = ["Notifier", "build_notifier"]
