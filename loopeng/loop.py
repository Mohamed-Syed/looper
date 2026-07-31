"""Loop controller — Discover -> Dispatch -> Verify -> Persist -> Decide.

`TaskRunner` executes one task end-to-end for its project, using models chosen
by that project's config. It is fully injected (gateway, store, notifier) so it
stays testable and provider-agnostic. Milestone notifications fire on the
transitions the user cares about (Plan 2, Section 12.4).
"""

from __future__ import annotations

import asyncio
import os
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
from .repo import Repository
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

    def _repository(self, project: ProjectConfig) -> Repository | None:
        """Repository handle for repo-backed projects, else None (greenfield)."""
        if not project.repository:
            return None
        token = os.environ.get(project.repository.token_env, "")
        return Repository(project.repository, self._cfg.paths.repos, token,
                          self._cfg.loop.command_timeout_s)

    async def _context_for(self, repo: Repository | None, ws: Path) -> str:
        """Codebase context for the leader/worker.

        Greenfield: a snapshot of whatever exists. Repo-backed: the tracked file
        tree plus a size-capped snapshot, so the models edit real code rather
        than inventing it.
        """
        if repo is None:
            return files.snapshot(ws)
        tree = await repo.file_tree(ws)
        return (f"Repository file tree (tracked files):\n{tree}\n\n"
                f"File contents (truncated to fit):\n{files.snapshot(ws)}")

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

    async def _apply(self, ws: Path, reply: str,
                     authored: set[str] | None = None) -> None:
        parsed = files.parse_blocks(reply)
        written, rejected = files.write_files(ws, parsed)
        if authored is not None:
            authored.update(written)   # exact change set for the git commit
        if rejected:
            trace("files.rejected", workspace=str(ws), paths=rejected)

    # ---- stages ----------------------------------------------------------

    async def _dispatch(self, plan: Plan, ws: Path, worker: Worker,
                        concurrency: int, codebase: str = "",
                        authored: set[str] | None = None) -> None:
        sem = asyncio.Semaphore(max(1, concurrency))
        # On a repo-backed task the workers must edit EXISTING code, so the
        # current codebase is part of every subtask's context.
        shared = plan.notes
        if codebase:
            shared = (f"{plan.notes}\n\nYou are modifying an EXISTING codebase. "
                      f"Re-emit complete files for anything you change; keep "
                      f"existing conventions and do not delete unrelated code.\n"
                      f"{codebase}")

        async def one(sub):
            async with sem:
                reply = await worker.generate(
                    f"Subtask: {sub.title}\n\n{sub.instructions}",
                    context=shared)
            await self._apply(ws, reply, authored)

        await asyncio.gather(*(one(s) for s in plan.subtasks))
        trace("dispatch.done", subtasks=len(plan.subtasks))

    async def _fix(self, task: Task, ws: Path, worker: Worker,
                   feedback: str, reason: str,
                   authored: set[str] | None = None) -> None:
        trace("fix.start", task=task.id, reason=reason)
        reply = await worker.generate(
            f"Fix the project so the failure below is resolved.\n"
            f"Original task:\n{task.description}\n\n"
            f"Current workspace:\n{files.snapshot(ws)}",
            feedback=feedback)
        await self._apply(ws, reply, authored)

    async def _verify_loop(self, task: Task, ws: Path, worker: Worker,
                           commands: list[str],
                           authored: set[str] | None = None) -> bool:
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
            await self._fix(task, ws, worker, r.output,
                            "verification-failure", authored)
        return False

    async def _security_loop(self, task: Task, ws: Path, worker: Worker,
                             security: SecurityAgent, commands: list[str],
                             authored: set[str] | None = None) -> bool:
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
                                "verification-failure", authored)
        return False

    def _publish(self, task: Task, ws: Path) -> Path:
        dest = self._cfg.paths.outputs / task.project_id / task.id
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(ws, dest, ignore=shutil.ignore_patterns(
            ".git", "__pycache__", "node_modules", ".venv",
            ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox"))
        return dest

    async def _publish_to_repo(self, task: Task, ws: Path,
                               project: ProjectConfig,
                               repo: Repository) -> None:
        """Repo-backed publish: commit, push a branch, and open a pull request."""
        rc = repo.config
        branch = f"{rc.branch_prefix}{task.id}"
        title = task.description.strip().splitlines()[0][:120]
        message = f"{title}\n\nAutomated change for task {task.id}."

        # Commit exactly what the agents authored — never a blanket `add -A`,
        # which would sweep in artifacts created by verification commands.
        authored = repo.load_authored(ws)
        push = await repo.commit_and_push(ws, branch, message, paths=authored)
        if not push.ok:
            await self._terminal(
                task, "failed", f"push failed:\n{push.output}",
                Milestone.NEEDS_ATTENTION)
            return

        if rc.publish != "pull_request":
            await self._terminal(
                task, "published",
                f"pushed branch {branch} to {rc.url}",
                Milestone.TASK_COMPLETED, f"branch: {branch}")
            return

        from .integrations import GitHubClient
        token = os.environ.get(rc.token_env, "")
        gh = GitHubClient(token)
        try:
            body = (f"Automated by the Autonomous AI pipeline.\n\n"
                    f"**Task `{task.id}`**\n\n{task.description}\n\n"
                    f"### Verification\n```\n{task.result[:2000]}\n```\n\n"
                    f"All gates passed (tests, security scan, review) and the "
                    f"change was approved by a human before this PR was opened.")
            pr = await gh.create_pull_request(
                rc.url, head=branch, base=rc.base_branch,
                title=title, body=body)
        finally:
            await gh.aclose()

        await self._terminal(
            task, "published",
            f"pull request #{pr.number} opened: {pr.url}\n\n"
            f"branch: {branch}\n\nlast verification:\n{task.result}",
            Milestone.TASK_COMPLETED, f"PR #{pr.number}: {pr.url}")

    async def _finalize_publish(self, task: Task, ws: Path) -> None:
        project = self._cfg.project(task.project_id)
        repo = self._repository(project)
        if repo is not None:
            await self._publish_to_repo(task, ws, project, repo)
            return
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

        repo = self._repository(project)
        authored: set[str] = set()   # exact files the agents wrote

        try:
            # 0. CHECKOUT — repo-backed projects edit REAL code, so the
            #    repository is cloned onto a fresh task branch before planning.
            codebase = ""
            if repo is not None:
                self._set(task, "checkout")
                await repo.checkout_task(task.project_id, ws, task.id)
                codebase = await self._context_for(repo, ws)

            # 1. PLAN — informed by project memory and, for repo-backed tasks,
            #    by the existing codebase.
            self._set(task, "planning")
            plan = await leader.plan(
                task.description,
                memory=self._memory(task.project_id).read(),
                codebase=codebase)

            # 2. DISPATCH
            self._set(task, "working")
            await self._dispatch(plan, ws, worker, project.worker_concurrency,
                                 codebase=codebase, authored=authored)

            # 3. VERIFY
            self._set(task, "verifying")
            if not await self._verify_loop(task, ws, worker, commands, authored):
                await self._terminal(task, "failed", task.result,
                                     Milestone.BUILD_FAILED)
                return

            # 4. SECURE
            self._set(task, "securing")
            if not await self._security_loop(task, ws, worker, security, commands,
                                             authored):
                await self._terminal(task, "blocked", task.result,
                                     Milestone.NEEDS_ATTENTION)
                return

            # 5. REVIEW (maker/checker). For a repo-backed task the DIFF is the
            #    unit of review — far more useful than the whole codebase.
            self._set(task, "reviewing")
            await self._emit(Milestone.READY_FOR_REVIEW, task)
            if repo is not None:
                changes = await repo.diff(ws, sorted(authored))
                if not changes.strip():
                    await self._terminal(
                        task, "failed",
                        "the task produced no changes to the repository",
                        Milestone.NEEDS_ATTENTION)
                    return
                review_material = f"Diff of proposed changes:\n{changes}"
                # persist the change set for the (later) approved publish pass
                repo.save_authored(ws, sorted(authored))
            else:
                review_material = files.snapshot(ws)
            review = await leader.review(
                task.description, review_material, task.result)
            if review.verdict == "revise":
                await self._fix(task, ws, worker, review.feedback,
                                "reviewer-revise", authored)
                if not await self._verify_loop(task, ws, worker, commands, authored):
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
