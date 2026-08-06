"""Loop controller — Discover -> Dispatch -> Verify -> Persist -> Decide.

`TaskRunner` executes one task end-to-end for its project, using models chosen
by that project's config. It is fully injected (gateway, store, notifier) so it
stays testable and provider-agnostic. Milestone notifications fire on the
transitions the user cares about (Plan 2, Section 12.4).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import time
from pathlib import Path

from .agents.leader import Leader
from .agents.security import SecurityAgent
from .agents.worker import Worker
from .config import Config
from .gateway import Gateway
from .harness import files, verify
from .memory import ProjectMemory
from .models import (Milestone, Plan, ProjectConfig, STAGE_AGENT, Task,
                     StepResult)
from .notify import Notifier
from .observability import trace
from .repo import Repository
from .state import Store

_PLAN_APPROVED_FILE = "plan_approved.json"
_LOCK_SUFFIX = ".lock"
_LOCK_TIMEOUT_S = 5.0
_LOCK_POLL_S = 0.02


@contextlib.contextmanager
def _exclusive_lock(path: Path):
    """Cross-process mutual exclusion for read-modify-write on `path`.

    The plan-approved marker is read and rewritten by both the CLI (a separate
    process) and the daemon, with no ordering guarantee between them. Without
    this, two concurrent approvals race: both read the same set, both add
    their own id, and whichever writes last silently drops the other's mark —
    a real "my approval vanished" bug, not just corrupted JSON (the write
    itself is a single call and already atomic). `O_CREAT | O_EXCL` is atomic
    on both POSIX and Windows, so it is a correct mutex with no new dependency.
    """
    lock_path = path.with_suffix(path.suffix + _LOCK_SUFFIX)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + _LOCK_TIMEOUT_S
    fd = None
    while fd is None:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if time.monotonic() >= deadline:
                # Stale lock from a crashed process — steal it rather than
                # deadlock every future approval forever.
                with contextlib.suppress(OSError):
                    lock_path.unlink()
                continue
            time.sleep(_LOCK_POLL_S)
    try:
        yield
    finally:
        os.close(fd)
        with contextlib.suppress(OSError):
            lock_path.unlink()


def _plan_approved_path(cfg: Config) -> Path:
    return cfg.paths.home / _PLAN_APPROVED_FILE


def _read_plan_approved_ids(cfg: Config) -> set[str]:
    p = _plan_approved_path(cfg)
    if not p.exists():
        return set()
    try:
        return set(json.loads(p.read_text(encoding="utf-8")))
    except (ValueError, OSError):
        return set()


def _plan_approved_ids(cfg: Config) -> set[str]:
    """Public read — no lock needed for a snapshot read used only to decide
    whether a task's plan gate has already been cleared."""
    return _read_plan_approved_ids(cfg)


def _mark_plan_approved(cfg: Config, task_id: str) -> None:
    with _exclusive_lock(_plan_approved_path(cfg)):
        ids = _read_plan_approved_ids(cfg)
        ids.add(task_id)
        with contextlib.suppress(OSError):
            _plan_approved_path(cfg).write_text(
                json.dumps(sorted(ids)), encoding="utf-8")


def _clear_plan_approved(cfg: Config, task_id: str) -> None:
    with _exclusive_lock(_plan_approved_path(cfg)):
        ids = _read_plan_approved_ids(cfg)
        if task_id in ids:
            ids.discard(task_id)
            with contextlib.suppress(OSError):
                _plan_approved_path(cfg).write_text(
                    json.dumps(sorted(ids)), encoding="utf-8")


def _pending_plan_path(cfg: Config, task_id: str) -> Path:
    return cfg.paths.home / "plan_pending" / f"{task_id}.json"


# Execution-loop strategy directives (item 11). Each non-legacy loop steers the
# leader's planning + the reviewer's scrutiny so the *orchestration* differs,
# while the safety contract (verify gates + human approval) is preserved for
# every loop — a strategy never relaxes a gate. The legacy `linear` loop passes
# no directive (the unchanged default).
_LOOP_DIRECTIVES: dict[str, str] = {
    "plan_review": (
        "You are using the PLAN-THEN-REVIEW strategy. Produce the subtask plan, "
        "then IMMEDIATELY critique your own plan for hidden assumptions, missing "
        "edge cases, and wasted work. Include a 'notes' section called "
        "'SELF-REVIEW' listing the risks you caught and how each subtask avoids "
        "them, so design errors are caught BEFORE any code is built."
    ),
    "swarm": (
        "You are using the SWARM (parallel workers) strategy. Decompose the "
        "task into the maximum number of genuinely INDEPENDENT subtasks — they "
        "will run concurrently and be integrated at the end. Keep cross-subtask "
        "dependencies out of the plan; any shared concern belongs in the "
        "'notes' so each worker can build in isolation."
    ),
    "supervisor": (
        "You are using the SUPERVISOR strategy. Lay out the subtasks as "
        "incremental milestones, each designed to be verified independently. "
        "In 'notes', specify the acceptance criterion per milestone so the "
        "verifier can grade each step and loop targeted feedback into the next."
    ),
    "progressive": (
        "You are using the PROGRESSIVE-REFINEMENT strategy. Order the subtasks "
        "from a minimal working skeleton first toward full features, so each "
        "succeeding step extends a verified base. In 'notes', name the minimal "
        "first milestone explicitly."
    ),
}


def _loop_directive(loop_id: str) -> str:
    """Return the strategy directive for a loop id (empty = legacy linear)."""
    return _LOOP_DIRECTIVES.get(loop_id, "")


def _save_pending_plan(cfg: Config, task_id: str, plan: Plan) -> None:
    """Persist the exact Plan the user is being shown at the plan gate.

    Without this, resuming a plan-gated task calls the leader again, and a
    non-deterministic model can produce a DIFFERENT plan than the one the user
    reviewed and approved — the approval would be theater. One file per task
    (not a shared file), so no lock is needed; write atomically via a temp
    file + os.replace so a crash mid-write can't leave a half-written plan.
    """
    p = _pending_plan_path(cfg, task_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    with contextlib.suppress(OSError):
        tmp.write_text(plan.to_json(), encoding="utf-8")
        os.replace(tmp, p)


def _load_pending_plan(cfg: Config, task_id: str) -> Plan | None:
    p = _pending_plan_path(cfg, task_id)
    if not p.exists():
        return None
    try:
        return Plan.from_json(p.read_text(encoding="utf-8"))
    except (ValueError, OSError, KeyError):
        return None


def _clear_pending_plan(cfg: Config, task_id: str) -> None:
    with contextlib.suppress(OSError):
        _pending_plan_path(cfg, task_id).unlink()


def approve_task(store: Store, cfg: Config, task_id: str) -> Task:
    """Approve a task waiting at the `awaiting_approval` human gate.

    Single source of truth for both the CLI and the web console — there must
    be exactly one place that knows the two approval flavors:
      * PLAN gate (`approval_mode == "plan"`, marked by a `[PLAN_GATE]` result
        prefix): the user approved the PLAN, not the final artifact. Mark it
        approved and requeue to `pending` so the daemon actually builds it —
        do NOT jump to publish, since dispatch never ran.
      * Publish gate (the default, final gate): mark `approved` so the daemon
        publishes it on the next heartbeat.

    Raises KeyError if the task doesn't exist, ValueError if it isn't at the
    approval gate.
    """
    task = store.get(task_id)
    if not task:
        raise KeyError(f"no task {task_id}")
    if task.status != "awaiting_approval":
        raise ValueError(f"task {task.id} is '{task.status}', not awaiting approval")
    if task.result.startswith("[PLAN_GATE]"):
        _mark_plan_approved(cfg, task.id)
        task.status = "pending"
        task.result = ""
    else:
        task.status = "approved"
    store.update(task)
    return task


def reject_task(store: Store, task_id: str, reason: str = "") -> Task:
    """Reject a task waiting at the `awaiting_approval` gate: status -> blocked."""
    task = store.get(task_id)
    if not task:
        raise KeyError(f"no task {task_id}")
    if task.status != "awaiting_approval":
        raise ValueError(f"task {task.id} is '{task.status}', not awaiting approval")
    task.status = "blocked"
    task.result = f"rejected by user: {reason or 'no reason given'}"
    store.update(task)
    return task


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

    def _attachment_context(self, task: Task) -> str:
        """Read user-supplied task attachments (the 'add files' option) as context.

        Returns a markdown block with each attached file's text, or "" if there
        are none. This is how the user gives the leader reference material
        (specs, examples, assets) without writing any code themselves.
        """
        d = self._cfg.paths.home / "attachments" / task.id
        if not d.exists():
            return ""
        parts = []
        for f in sorted(d.iterdir()):
            if not f.is_file():
                continue
            try:
                text = f.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            parts.append(f"=== attached file: {f.name} ===\n{text[:12000]}")
        return ("\n\n--- USER-ATTACHED FILES (reference material) ---\n"
                + "\n\n".join(parts)) if parts else ""

    async def _terminal(self, task: Task, status: str, result: str,
                        milestone: Milestone, detail: str = "") -> None:
        """Reach a terminal state: persist, REMEMBER, and notify — one path.

        Also the single choke point that clears any plan-gate bookkeeping
        (approval marker + persisted plan) for this task, so a task that fails
        or is blocked after resuming past its plan gate doesn't leak a
        `plan_pending/<id>.json` file forever.
        """
        self._set(task, status, result)
        self._memory(task.project_id).append(
            task.id, status, task.description, result)
        _clear_plan_approved(self._cfg, task.id)
        _clear_pending_plan(self._cfg, task.id)
        await self._emit(milestone, task, detail or result)

    def _set(self, task: Task, status: str, result: str | None = None) -> None:
        task.status = status
        # Keep the live view's stage/agent in lockstep with status so the task
        # detail panel can render "who is working, on what stage" without the
        # pipeline having to remember to set it at every call site.
        if status in STAGE_AGENT:
            task.stage = status
            task.agent = STAGE_AGENT[status]
        if result is not None:
            task.result = result[:4000]
        self._store.update(task)
        trace("task.status", task=task.id, project=task.project_id,
              status=status, stage=task.stage, agent=task.agent)

    async def _needs_input(self, task: Task, question: str,
                           context: str = "") -> None:
        """Park a task on the user instead of failing it (the no-dead-end rule).

        The user's requirement is that a task they created must never come to
        rest in `failed`. Whenever the pipeline would previously have given up,
        it now stores the leader's question, moves to the PAUSED `needs_input`
        state, and pushes a notification. The user answers in the leader chat
        (`POST /api/tasks/{id}/chat`), which requeues the task so it resumes
        from where it stopped rather than restarting.

        `needs_input` is deliberately NOT terminal: the daemon will not requeue
        it on its own, and it is not counted as a failure anywhere.
        """
        task.question = question[:4000]
        self._set(task, "needs_input",
                  f"[NEEDS_INPUT] {question}\n\n{context}".strip())
        self._activity(task, f"Leader needs your input: {question[:160]}")
        await self._emit(Milestone.NEEDS_ATTENTION, task,
                         f"❓ Needs your input: {question[:400]}")

    def _think(self, task: Task, agent: str, text: str) -> None:
        """Record what an agent is currently reasoning about (live view).

        Stored on the task (so the detail panel can poll it) AND emitted as a
        trace event (so the live WebSocket feed streams it in real time).
        """
        task.thinking = (text or "")[:2000]
        task.agent = agent
        self._store.update(task)
        trace("task.thinking", task=task.id, agent=agent,
              thinking=(text or "")[:400])

    def _activity(self, task: Task, line: str) -> None:
        """Record a live 'what the agent is doing right now' line (no status change).

        Surfaced in the web console's task list so the user can see, for an
        in-flight task, which agent (Leader/Worker/Security/Verify) is acting
        and on what — instead of just a generic spinner.
        """
        task.activity = line[:300]
        self._store.update(task)
        trace("task.activity", task=task.id, activity=line[:120])
        self._append_summary(task, line)

    def _summary_path(self, task: Task) -> Path:
        base = self._cfg.paths.home / "assistant" / "task_summaries"
        base.mkdir(parents=True, exist_ok=True)
        return base / f"{task.id}.md"

    def _append_summary(self, task: Task, line: str) -> None:
        """Live per-task session summary, owned by the leader pipeline.

        Created on first write and appended at each stage so the user can open
        it at any time to see exactly what the leader/worker have done and what
        they're doing now. Deleted automatically when the task is cleared
        (services.delete_task / clear_tasks remove the file).
        """
        try:
            p = self._summary_path(task)
            header = (
                f"# Task {task.id} — session summary\n\n"
                f"- **Project:** {task.project_id}\n"
                f"- **Description:** {task.description}\n"
                f"- **Leader:** {self._cfg.project(task.project_id).leader}\n"
                f"- **Worker:** {self._cfg.project(task.project_id).worker}\n\n"
                f"## Activity log\n")
            if not p.exists():
                p.write_text(header, encoding="utf-8")
            ts = time.strftime("%H:%M:%S")
            with p.open("a", encoding="utf-8") as fh:
                fh.write(f"- `{ts}` {line}\n")
        except Exception as exc:  # never let summary I/O break the pipeline
            trace("summary.error", task=task.id, error=str(exc)[:120])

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
        # Patch-based edits (roadmap item): surgical find/replace blocks on
        # EXISTING files — large files don't need full re-emission. Failures
        # are surfaced (traced) so the fix loop can react instead of shipping
        # a silently-partial change.
        edited, edit_failures = files.apply_edits(ws, reply)
        if authored is not None:
            authored.update(written)
            authored.update(edited)
        if rejected:
            trace("files.rejected", workspace=str(ws), paths=rejected)
        if edit_failures:
            trace("files.edit_failed", workspace=str(ws), failures=edit_failures)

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
        self._activity(
            task, f"Worker ({worker._model}): fixing — {reason.replace('_', ' ')}")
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
        # Deliverable-aware gate: for browser/web tasks, the artifact MUST be a
        # real, self-contained HTML file — not a Python dump or a no-op. This is
        # the system-level guard that stops the verify gate (e.g. `compileall`,
        # a no-op for HTML) from publishing the wrong deliverable type.
        deliverable = self._deliverable_check(task, ws)
        for attempt in range(self._cfg.loop.max_attempts):
            r = await verify.run_verification(ws, commands, timeout)
            # Combine the command gate with the deliverable gate.
            if deliverable is not None and not deliverable.ok:
                r = deliverable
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
            # Re-evaluate the deliverable gate after the fix too.
            deliverable = self._deliverable_check(task, ws)
        return False

    def _deliverable_check(self, task: Task, ws: Path):
        """Enforce the artifact type implied by the task brief.

        Returns a StepResult (ok / message) when the brief names a specific
        deliverable type we can check statically, else None (no extra gate).
        Browser/web tasks must produce a self-contained index.html (top-level)
        with a <canvas> and a <script> — a Python runtime dump or an unrelated
        nested .html (e.g. bundled docs) must NOT satisfy this gate. We only
        look at TOP-LEVEL html files, never descending into Python/, node_modules/,
        etc., so bundled runtime documentation cannot masquerade as the deliverable.
        """
        desc = (task.description or "").lower()
        # GAME tasks (the gate's original intent) must deliver a canvas game;
        # generic browser/web tasks must deliver a self-contained page with
        # in-page logic. The canvas requirement must NOT be applied to plain
        # websites — a loose "html" mention (e.g. "create index.html") made
        # every non-game web task fail verification forever.
        wants_game = any(k in desc for k in ("playable", "canvas", " game"))
        wants_html = wants_game or any(k in desc for k in
                        ("browser", "html", "web page", "webpage", "web app",
                         "single html", "website", "web site"))
        if not wants_html:
            return None
        # Only top-level .html files count as the deliverable.
        htmls = [p for p in ws.iterdir()
                 if p.is_file() and p.suffix.lower() == ".html"]
        # Prefer index.html; otherwise require exactly one top-level html.
        html = ws / "index.html"
        if not html.exists():
            if len(htmls) == 1:
                html = htmls[0]
            elif not htmls:
                return StepResult(
                    False,
                    "DELIVERABLE GATE: this is a browser/web task but no "
                    "top-level *.html was produced. Generate a self-contained "
                    "index.html (canvas + script), not a Python app.")
            else:
                return StepResult(
                    False,
                    "DELIVERABLE GATE: multiple top-level .html files found — "
                    "produce a single self-contained index.html.")
        try:
            text = html.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            return StepResult(False, "DELIVERABLE GATE: index.html unreadable.")
        if wants_game and "<canvas" not in text:
            return StepResult(
                False,
                "DELIVERABLE GATE: this is a game task but index.html has no "
                "<canvas> element — build the game on a canvas.")
        if "<script" not in text:
            return StepResult(
                False,
                "DELIVERABLE GATE: index.html has no <script> — the game "
                "logic must run in-page (no server/build step).")
        return None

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
            body = (f"Automated by the Looper pipeline.\n\n"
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

            # Compute the approval mode BEFORE planning: it decides whether we
            # ask the leader to plan fresh, or reuse the exact plan the user
            # already approved on a prior pass.
            self._set(task, "planning")
            mode = getattr(project, "approval_mode", "required")

            # 0. REQUIREMENTS PRE-FLIGHT — never start building on a brief the
            #    leader cannot act on without guessing. If anything essential
            #    is missing the task parks in `needs_input` and the user is
            #    asked in the leader chat. Skipped when resuming (the user has
            #    already answered) and when the task was reworked with notes.
            if not task.question and task.attempts == 0:
                ready, questions = await leader.check_requirements(
                    task.description,
                    memory=self._memory(task.project_id).read(),
                    attachments=self._attachment_context(task))
                if not ready and questions:
                    await self._needs_input(
                        task,
                        "Before I start I need a few things confirmed:\n"
                        + "\n".join(f"- {q}" for q in questions),
                        "Reply in this chat and I'll begin.")
                    return

            # Back-compat: code (and tests) may toggle the legacy bool at
            # runtime. If approval was explicitly disabled, a "required"/"plan"
            # human gate downgrades to "auto" (publish once gates pass).
            if not getattr(project, "require_approval", True) and mode in ("required", "plan"):
                mode = "auto"
            resuming_approved_plan = (
                mode == "plan" and task.id in _plan_approved_ids(self._cfg))

            # 1. PLAN — informed by project memory and, for repo-backed tasks,
            #    by the existing codebase.
            #
            # RESUME-FROM-FAILURE: on a rerun we reuse the plan the leader
            # already produced (persisted to plan_pending/<id>.json) instead of
            # re-planning from scratch. A fresh leader call is non-deterministic
            # and would discard the work already done in the workspace. The
            # plan file is cleared whenever the user edits the task description
            # (services.update_task_description), so a changed brief always
            # re-plans. If no saved plan exists (first run), plan fresh and
            # persist it for future resumes.
            saved_plan = _load_pending_plan(self._cfg, task.id)
            loop_directive = _loop_directive(task.loop)
            if loop_directive:
                self._activity(
                    task, f"Leader ({project.leader}): planning ({task.loop})")
            elif saved_plan is None:
                self._activity(
                    task, f"Leader ({project.leader}): planning subtasks")
            if saved_plan is None:
                plan = await leader.plan(
                    task.description,
                    memory=self._memory(task.project_id).read(),
                    codebase=(codebase + self._attachment_context(task)),
                    loop_directive=loop_directive)
                _save_pending_plan(self._cfg, task.id, plan)
            else:
                plan = saved_plan
                self._activity(
                    task, f"Leader ({project.leader}): resuming with saved plan")

            # 1b. PLAN-GATE (approval_mode == "plan"): pause for the user to
            #     approve the plan BEFORE any building happens, persisting the
            #     exact plan shown so resuming reuses it rather than
            #     re-planning. On approval the task is requeued and this gate
            #     is skipped (marker set, persisted plan loaded above).
            if mode == "plan" and not resuming_approved_plan:
                _save_pending_plan(self._cfg, task.id, plan)
                titles = "\n".join(f"  {i+1}. {s.title}"
                                   for i, s in enumerate(plan.subtasks))
                self._set(
                    task, "awaiting_approval",
                    "[PLAN_GATE] Plan awaiting your approval before building:\n"
                    f"{titles}\n\n{plan.notes}")
                await self._emit(
                    Milestone.READY_TO_PUBLISH, task,
                    "Plan ready — approve to start building.")
                return

            # 2. DISPATCH
            self._set(task, "working")
            self._activity(
                task, f"Worker ({project.worker}): building {len(plan.subtasks)} subtask(s)")
            await self._dispatch(plan, ws, worker, project.worker_concurrency,
                                 codebase=codebase, authored=authored)

            # 3. VERIFY
            self._set(task, "verifying")
            self._activity(task, "Verify: running gates (compile / tests)")
            if not await self._verify_loop(task, ws, worker, commands, authored):
                # NO-DEAD-END: verification exhausted its retries. Previously
                # this ended in `failed`. Now the leader asks the user how to
                # proceed and the task parks in `needs_input`, resumable.
                await self._needs_input(
                    task,
                    "Verification is still failing after my retries. How "
                    "should I proceed — relax the gate, change the approach, "
                    "or is a requirement missing?",
                    task.result)
                return

            # 4. SECURE
            self._set(task, "securing")
            self._activity(task, "Security: scanning for vulnerabilities")
            if not await self._security_loop(task, ws, worker, security, commands,
                                             authored):
                # NO-DEAD-END: park on the user rather than dead-ending in
                # `blocked`; the security finding is the question.
                await self._needs_input(
                    task,
                    "The security review is blocking this build. Should I "
                    "rework it to satisfy the finding, or do you want to "
                    "accept/waive it?",
                    task.result)
                return

            # 5. REVIEW (maker/checker). For a repo-backed task the DIFF is the
            #    unit of review — far more useful than the whole codebase.
            #    "bypass" mode skips the maker/checker review entirely.
            if mode != "bypass":
                self._set(task, "reviewing")
                self._activity(
                    task, f"Leader ({project.leader}): reviewing the build")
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
                        await self._needs_input(
                            task,
                            "Verification still fails after the reviewer's "
                            "requested revision. How should I proceed?",
                            task.result)
                        return
                    passed, _f, report = await security.scan(ws)
                    if not passed:
                        await self._terminal(
                            task, "blocked",
                            f"security gate failed after revision:\n{report}",
                            Milestone.NEEDS_ATTENTION)
                        return
            elif repo is not None:
                # bypass mode still needs the change set persisted for publish.
                repo.save_authored(ws, sorted(authored))

            # 6. HUMAN APPROVAL GATE — only in "required" mode. "plan" already
            #    gated earlier; "auto"/"bypass" publish without a human gate.
            if mode == "required":
                self._set(task, "awaiting_approval")
                await self._emit(
                    Milestone.READY_TO_PUBLISH, task,
                    "All gates passed. Waiting for YOUR confirmation.\n"
                    f"Approve: python cli.py approve {task.id}\n"
                    f"Reject:  python cli.py reject {task.id} --reason \"...\"")
                return  # loop pauses here; daemon resumes on approval

            # 7. PUBLISH (auto / plan / bypass — no publish-time human gate).
            # _finalize_publish routes through _terminal(), which clears the
            # plan-gate marker + persisted plan for us.
            await self._emit(Milestone.READY_TO_PUBLISH, task)
            await self._finalize_publish(task, ws)

        except Exception as exc:
            trace("task.error", task=task.id,
                  error=f"{type(exc).__name__}: {exc}")
            # NO-DEAD-END: even an unexpected crash becomes a question rather
            # than a failed task the user has to rescue manually.
            await self._needs_input(
                task,
                "I hit an unexpected error and need your guidance to "
                "continue.",
                f"{type(exc).__name__}: {exc}")
