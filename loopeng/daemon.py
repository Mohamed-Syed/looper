"""Daemon — the always-on heartbeat driving all projects.

Every heartbeat it discovers pending tasks (any project), dispatches them into
a bounded pool, refreshes STATE.md, and shuts down cleanly on SIGTERM/SIGINT
letting in-flight tasks finish.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal

from . import observability
from .config import load
from .discover import DiscoverySource, GitHubIssuesSource, QueueSource
from .gateway import build_gateway
from .loop import TaskRunner
from .notify import build_notifier
from .observability import log, trace
from .state import Store


class Daemon:
    def __init__(self) -> None:
        self._cfg = load()
        self._cfg.paths.ensure()
        observability.setup(self._cfg.paths.logs)
        self._store = Store(self._cfg.paths.db)
        self._discovery = self._build_discovery()  # DISCOVER (pluggable chain)
        self._gateway = build_gateway(self._cfg.gateway)
        self._notifier = build_notifier(self._cfg.notify)
        self._runner = TaskRunner(self._cfg, self._store, self._gateway,
                                  self._notifier)
        self._stop = asyncio.Event()
        self._running: set[asyncio.Task] = set()

    def _build_discovery(self) -> list[DiscoverySource]:
        """Chain the configured discovery sources (queue always last).

        External sources are opt-in via env: set LOOPER_GH_ISSUES_REPO to
        turn open GitHub issues in that repo into tasks. Every source runs
        each heartbeat; tasks are deduped by their stable ids.
        """
        sources: list[DiscoverySource] = []
        repo = os.environ.get("LOOPER_GH_ISSUES_REPO", "")
        if repo:
            sources.append(GitHubIssuesSource(
                self._store, repo=repo,
                project=os.environ.get("LOOPER_GH_ISSUES_PROJECT", "project1"),
                loop=os.environ.get("LOOPER_GH_ISSUES_LOOP", "linear"),
                token=(os.environ.get("LOOPER_GH_ISSUES_TOKEN")
                       or os.environ.get("GITHUB_TOKEN", ""))))
        sources.append(QueueSource(self._store))
        return sources

    def _spawn(self, task) -> None:
        t = asyncio.create_task(self._runner.run(task), name=f"task-{task.id}")
        self._running.add(t)
        t.add_done_callback(self._running.discard)

    async def _heartbeat(self) -> None:
        # The OUTER engine: DISCOVER -> run inner pipeline (which REMEMBERs) ->
        # DECIDE (loop again after heartbeat, or wait if idle).
        while not self._stop.is_set():
            # DISCOVER: find and claim the next tasks to run.
            capacity = max(0, self._cfg.loop.max_tasks - len(self._running))
            if capacity:
                for source in self._discovery:
                    # a blocking source (GitHub API) must not stall the loop
                    try:
                        for task in await asyncio.to_thread(source.discover, capacity):
                            trace("discover.claimed", task=task.id,
                                  project=task.project_id, source=type(source).__name__)
                            self._spawn(task)
                    except Exception as exc:  # noqa: BLE001 — one bad source never kills the heartbeat
                        trace("discover.error", source=type(source).__name__,
                              error=str(exc)[:160])
            # Resume approved tasks past the human gate: finish PUBLISH.
            for task in self._store.claim_approved(10):
                trace("approval.publishing", task=task.id, project=task.project_id)
                t = asyncio.create_task(self._runner.publish_approved(task),
                                        name=f"publish-{task.id}")
                self._running.add(t)
                t.add_done_callback(self._running.discard)
            self._store.write_state_md(self._cfg.paths.state_md)
            # DECIDE: sleep until the next heartbeat (or an early stop signal).
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._stop.wait(),
                                       timeout=self._cfg.loop.heartbeat_seconds)

    async def run(self) -> None:
        self._store.init()
        requeued = self._store.recover_stuck()
        if requeued:
            log.info("requeued %d task(s) from a previous run", requeued)
        trace("daemon.start", projects=sorted(self._cfg.projects),
              max_tasks=self._cfg.loop.max_tasks,
              gateway=self._cfg.gateway.base_url,
              notify=self._cfg.notify.provider)

        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            with contextlib.suppress(NotImplementedError):  # unsupported on Windows
                loop.add_signal_handler(sig, self._stop.set)

        try:
            await self._heartbeat()
        finally:
            if self._running:
                log.info("waiting for %d in-flight task(s)...", len(self._running))
                await asyncio.gather(*self._running, return_exceptions=True)
            self._store.write_state_md(self._cfg.paths.state_md)
            await self._gateway.aclose()
            await self._notifier.aclose()
            trace("daemon.stop")


def main() -> None:
    asyncio.run(Daemon().run())


if __name__ == "__main__":
    main()
