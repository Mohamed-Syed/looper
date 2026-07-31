"""Loop controller — Discover -> Dispatch -> Verify -> Persist -> Decide.

`TaskRunner` executes one task end-to-end for its project, using models chosen
by that project's config. It is fully injected (gateway, store, notifier) so it
stays testable and provider-agnostic. Milestone notifications fire on the
transitions the user cares about (Plan 2, Section 12.4).
"""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

from .agents.leader import Leader
from .agents.security import SecurityAgent
from .agents.worker import Worker
from .config import Config
from .gateway import Gateway
from .harness import files, verify
from .memory import ProjectMemory
from .models import Milestone, Plan, ProjectConfig, Task
from .notify import Notifier
from .observability import trace
from .state import Store


class TaskRunner:
    def __init__(self, cfg: Config, store: Store, gateway: Gateway,
                 notifier: Notifier):
        self._cfg = cfg
        self._store = store
        self._gw = gateway
        self._notify = notifier

    # ---- helpers ---------------------------------------------------------

    def _workspace(self, task: Task) -> Path:
        ws = self._cfg.paths.workspaces / task.project_id / task.id
        ws.mkdir(parents=True, exist_ok=True)
        return ws

    def _memory(self, project_id: str) -> ProjectMemory:
        return ProjectMemory(self._cfg.paths.home / "memory", project_id)

    async def _terminal(self, task: Task, status: str, result: str,
                        milestone: Milestone, detail: str = "") -> None:
        """Reach a terminal state: persist, REMEMBER, and notify — one path."""
        self._set(task, status, result)
        self._memory(task.project_id).append(
            task.id, status, task.description, result)
        await self._emit(milestone, task, detail or result)

    def _set(self, task: Task, status: str, result: str | None = None) -> None:
        task.status = status
        if result is not None:
            task.result = result[:4000]
        self._store.update(task)
        trace("task.status", task=task.id, project=task.project_id, status=status)

    async def _emit(self, milestone: Milestone, task: Task, detail: str = "") -> None:
        try:
            await self._notify.send(milestone, task.project_id, task.id,
                                    task.description, detail)
        except Exception as exc:  # a notifier failure must never break the loop
            trace("notify.error", error=f"{type(exc).__name__}: {exc}")

    async def _apply(self, ws: Path, reply: str) -> None:
        parsed = files.parse_blocks(reply)
        _written, rejected = files.write_files(ws, parsed)
        if rejected:
            trace("files.rejected", workspace=str(ws), paths=rejected)

    # ---- stages ----------------------------------------------------------

    async def _dispatch(self, plan: Plan, ws: Path, worker: Worker,
                        concurrency: int) -> None:
        sem = asyncio.Semaphore(max(1, concurrency))

        async def one(sub):
            async with sem:
                reply = await worker.generate(
                    f"Subtask: {sub.title}\n\n{sub.instructions}",
                    context=plan.notes)
            await self._apply(ws, reply)

        await asyncio.gather(*(one(s) for s in plan.subtasks))
        trace("dispatch.done", subtasks=len(plan.subtasks))

    async def _fix(self, task: Task, ws: Path, worker: Worker,
                   feedback: str, reason: str) -> None:
        trace("fix.start", task=task.id, reason=reason)
        reply = await worker.generate(
            f"Fix the project so the failure below is resolved.\n"
            f"Original task:\n{task.description}\n\n"
            f"Current workspace:\n{files.snapshot(ws)}",
            feedback=feedback)
        await self._apply(ws, reply)

    async def _verify_loop(self, task: Task, ws: Path, worker: Worker,
                           commands: list[str]) -> bool:
        timeout = self._cfg.loop.command_timeout_s
        for attempt in range(self._cfg.loop.max_attempts):
            r = await verify.run_verification(ws, commands, timeout)
            if r.ok:
                task.result = r.output[:4000]
                return True
            task.attempts += 1
            self._store.update(task)
            if attempt == self._cfg.loop.max_attempts - 1:
                task.result = f"verification failed:\n{r.output}"[:4000]
                return False
            await self._fix(task, ws, worker, r.output, "verification-failure")
        return False

    async def _security_loop(self, task: Task, ws: Path, worker: Worker,
                             security: SecurityAgent, commands: list[str]) -> bool:
        for attempt in range(self._cfg.loop.max_attempts):
            passed, _f, report = await security.scan(ws)
            if passed:
                return True
            if attempt == self._cfg.loop.max_attempts - 1:
                task.result = f"security gate failed:\n{report}"[:4000]
                return False
            await self._fix(task, ws, worker, f"Security findings:\n{report}",
                            "security-findings")
            recheck = await verify.run_verification(
                ws, commands, self._cfg.loop.command_timeout_s)
            if not recheck.ok:
                await self._fix(task, ws, worker, recheck.output,
                                "verification-failure")
        return False

    def _publish(self, task: Task, ws: Path) -> Path:
        dest = self._cfg.paths.outputs / task.project_id / task.id
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(ws, dest, ignore=shutil.ignore_patterns(
            ".git", "__pycache__", "node_modules", ".venv",
            ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox"))
        return dest

    async def _finalize_publish(self, task: Task, ws: Path) -> None:
        dest = self._publish(task, ws)
        await self._terminal(
            task, "published",
            f"published to {dest}\n\nlast verification:\n{task.result}",
            Milestone.TASK_COMPLETED, f"output: {dest}")

    async def publish_approved(self, task: Task) -> None:
        """Publish a task the user has approved (status: publishing)."""
        ws = self._cfg.paths.workspaces / task.project_id / task.id
        if not ws.exists() or not any(ws.iterdir()):
            await self._terminal(
                task, "failed",
                "workspace missing at publish time — resubmit the task",
                Milestone.NEEDS_ATTENTION)
            return
        try:
            await self._finalize_publish(task, ws)
        except Exception as exc:
            await self._terminal(task, "failed", f"publish error: {exc}",
                                 Milestone.NEEDS_ATTENTION)

    # ---- orchestration ---------------------------------------------------

    async def run(self, task: Task) -> None:
        try:
            project: ProjectConfig = self._cfg.project(task.project_id)
        except KeyError as exc:
            self._set(task, "failed", str(exc))
            await self._emit(Milestone.NEEDS_ATTENTION, task, str(exc))
            return  # unknown project: don't write to a memory file for it

        ws = self._workspace(task)
        commands = task.verify_commands or project.verify
        leader = Leader(self._gw, project.leader, project.worker_concurrency)
        worker = Worker(self._gw, project.worker)
        security = SecurityAgent(
            self._gw, self._cfg.security.reviewer_model,
            self._cfg.security.block_severity, self._cfg.loop.command_timeout_s)

        try:
            # 1. PLAN — informed by project memory (the REMEMBER feedback loop).
            self._set(task, "planning")
            plan = await leader.plan(task.description,
                                     memory=self._memory(task.project_id).read())

            # 2. DISPATCH
            self._set(task, "working")
            await self._dispatch(plan, ws, worker, project.worker_concurrency)

            # 3. VERIFY
            self._set(task, "verifying")
            if not await self._verify_loop(task, ws, worker, commands):
                await self._terminal(task, "failed", task.result,
                                     Milestone.BUILD_FAILED)
                return

            # 4. SECURE
            self._set(task, "securing")
            if not await self._security_loop(task, ws, worker, security, commands):
                await self._terminal(task, "blocked", task.result,
                                     Milestone.NEEDS_ATTENTION)
                return

            # 5. REVIEW (maker/checker)
            self._set(task, "reviewing")
            await self._emit(Milestone.READY_FOR_REVIEW, task)
            review = await leader.review(
                task.description, files.snapshot(ws), task.result)
            if review.verdict == "revise":
                await self._fix(task, ws, worker, review.feedback, "reviewer-revise")
                if not await self._verify_loop(task, ws, worker, commands):
                    await self._terminal(task, "failed", task.result,
                                         Milestone.BUILD_FAILED)
                    return
                passed, _f, report = await security.scan(ws)
                if not passed:
                    await self._terminal(
                        task, "blocked",
                        f"security gate failed after revision:\n{report}",
                        Milestone.NEEDS_ATTENTION)
                    return

            # 6. HUMAN APPROVAL GATE — nothing publishes without the user's OK.
            if project.require_approval:
                self._set(task, "awaiting_approval")
                await self._emit(
                    Milestone.READY_TO_PUBLISH, task,
                    "All gates passed. Waiting for YOUR confirmation.\n"
                    f"Approve: python cli.py approve {task.id}\n"
                    f"Reject:  python cli.py reject {task.id} --reason \"...\"")
                return  # loop pauses here; daemon resumes on approval

            # 7. PUBLISH (auto-publish projects only)
            await self._emit(Milestone.READY_TO_PUBLISH, task)
            await self._finalize_publish(task, ws)

        except Exception as exc:
            trace("task.error", task=task.id,
                  error=f"{type(exc).__name__}: {exc}")
            await self._terminal(task, "failed", f"{type(exc).__name__}: {exc}",
                                 Milestone.NEEDS_ATTENTION)
