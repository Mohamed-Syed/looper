"""Discovery — the DISCOVER step of the outer engine.

A pluggable seam for "find the next task." The default `QueueSource` pulls
human-submitted tasks from the queue. The abstraction lets future autonomous
sources (scheduled work, leader-suggested follow-ups, webhook triggers) drop in
without touching the engine — keeping the outer loop modular and extensible.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from .models import Task
from .state import Store


class DiscoverySource(ABC):
    @abstractmethod
    def discover(self, limit: int) -> list[Task]:
        """Return up to `limit` tasks ready to run (already claimed/owned)."""


class QueueSource(DiscoverySource):
    """Default source: claim pending tasks from the shared queue."""

    def __init__(self, store: Store):
        self._store = store

    def discover(self, limit: int) -> list[Task]:
        return self._store.claim_pending(limit)
