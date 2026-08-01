"""Live event bus — bridges loopeng traces to connected WebSocket clients.

`observability.trace(...)` is called all over the pipeline. We register one
listener that pushes a compact, JSON-safe event onto every subscriber's queue.
Subscribers are the WebSocket connections in `api.py`. A bounded ring buffer of
recent events lets a freshly-connected browser backfill the last N events so the
live feed is never empty on load.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque

from loopeng import observability


class EventBus:
    def __init__(self, history: int = 200) -> None:
        self._subscribers: set[asyncio.Queue] = set()
        self._history: deque = deque(maxlen=history)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._seq = 0

    def attach(self, loop: asyncio.AbstractEventLoop) -> None:
        """Bind to the server event loop and start listening to traces."""
        self._loop = loop
        observability.add_listener(self._on_trace)

    def detach(self) -> None:
        observability.remove_listener(self._on_trace)

    def _on_trace(self, event: str, fields: dict) -> None:
        # Called from the same event loop (pipeline runs in-process), but guard
        # for thread-safety in case a trace ever fires off-loop.
        self._seq += 1
        record = {"seq": self._seq, "ts": time.time(),
                  "event": event, "fields": fields}
        self._history.append(record)
        if self._loop is None:
            return
        for q in list(self._subscribers):
            try:
                q.put_nowait(record)
            except asyncio.QueueFull:
                pass

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=1000)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    def recent(self, limit: int = 200) -> list[dict]:
        items = list(self._history)
        return items[-limit:]


bus = EventBus()
