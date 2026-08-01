"""Engine controller — runs the Looper daemon inside the web process.

The CLI starts the daemon as its own process (`python cli.py run`). The web
console instead owns the daemon as a background asyncio task in the same event
loop as the HTTP server, so the dashboard can start/stop the autonomous engine
with a button and stream its live events straight to the browser — no second
process, no polling a log file.

It reuses `loopeng.daemon.Daemon` verbatim; nothing about the pipeline is
reimplemented here. Only lifecycle (start / stop / status) is added.
"""

from __future__ import annotations

import asyncio
import contextlib
import time

from loopeng import observability
from loopeng.config import load
from loopeng.daemon import Daemon


class EngineController:
    """Owns a single in-process daemon instance and its lifecycle."""

    def __init__(self) -> None:
        self._daemon: Daemon | None = None
        self._task: asyncio.Task | None = None
        self._started_at: float | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def status(self) -> dict:
        cfg = load()
        in_flight = 0
        if self._daemon is not None:
            in_flight = len(getattr(self._daemon, "_running", ()))
        return {
            "running": self.running,
            "started_at": self._started_at,
            "uptime_s": (time.time() - self._started_at)
            if (self._started_at and self.running) else 0,
            "in_flight": in_flight,
            "heartbeat_s": cfg.loop.heartbeat_seconds,
            "max_tasks": cfg.loop.max_tasks,
            "gateway": cfg.gateway.base_url,
            "notify": cfg.notify.provider,
        }

    async def start(self) -> dict:
        if self.running:
            return {"ok": True, "already_running": True, **self.status()}
        # Fresh config each start so config edits take effect without a restart.
        load(force=True)
        self._daemon = Daemon()
        self._task = asyncio.create_task(self._daemon.run(), name="looper-daemon")
        self._started_at = time.time()
        observability.trace("web.engine.start")
        # Give the daemon a beat to run recover_stuck / first heartbeat.
        await asyncio.sleep(0.1)
        return {"ok": True, "already_running": False, **self.status()}

    async def stop(self) -> dict:
        if not self.running or self._daemon is None:
            return {"ok": True, "already_stopped": True, **self.status()}
        observability.trace("web.engine.stop.requested")
        # Daemon watches its internal asyncio.Event; signal it, then await.
        self._daemon._stop.set()  # noqa: SLF001 - deliberate lifecycle control
        timed_out = False
        with contextlib.suppress(asyncio.CancelledError):
            try:
                await asyncio.wait_for(self._task, timeout=30)
            except asyncio.TimeoutError:
                # Daemon didn't wind down in time (e.g. stuck on a gateway
                # call the stop-event check between iterations can't reach).
                # Cancel it outright rather than abandoning the reference —
                # dropping it without cancelling leaves the coroutine running
                # forever in the background (confirmed: it kept holding the
                # in-flight HTTP call after a real timeout during manual
                # testing), and the controller would still misreport "stopped"
                # while an orphaned task lingers.
                timed_out = True
                self._task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await self._task
        self._task = None
        self._started_at = None
        observability.trace("web.engine.stop.done", timed_out=timed_out)
        return {"ok": True, "already_stopped": False, "timed_out": timed_out,
                **self.status()}

    async def shutdown(self) -> None:
        """Best-effort stop for app shutdown."""
        with contextlib.suppress(Exception):
            await self.stop()
