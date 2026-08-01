"""Offline test for the four approval modes (required/plan/auto/bypass) and
the shared approve_task/reject_task functions used by BOTH the CLI and the web
console.

This test exists because a real bug was found: the CLI's `approve` command
only knew about the FINAL publish gate. For `approval_mode == "plan"`, calling
it set status to "approved", which the daemon publishes directly — skipping
DISPATCH entirely, since nothing was ever built. The fix centralizes the
approve/reject logic into `loopeng.loop.approve_task`/`reject_task`, used by
both `cli.py` and `webapp/services.py`. This test drives that shared function
directly (the same call the CLI makes) to prove the fix, and separately checks
whether the plan the user approved is the one that actually gets built.

Run: python -m tests.test_approval_modes
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="loop_approval_test_")
os.environ["LOOP_HOME"] = _TMP
os.environ.setdefault("LOOP_CONFIG_DIR",
                      str(Path(__file__).resolve().parent.parent / "config"))

from loopeng import observability
from loopeng.config import load
from loopeng.gateway.base import Gateway
from loopeng.loop import TaskRunner, approve_task, reject_task
from loopeng.loop import _plan_approved_ids
from loopeng.models import Milestone, Task
from loopeng.notify.base import Notifier
from loopeng.state import Store

FAILURES: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        print(f"  [OK ] {name}")
    else:
        FAILURES.append(f"{name} {detail}")
        print(f"  [FAIL] {name} {detail}")


class CountingPlanGateway(Gateway):
    """Returns a DIFFERENT plan on every PLAN call, so we can detect whether
    the loop reuses the plan the user saw, or silently re-plans from scratch.
    """

    def __init__(self):
        self.plan_calls = 0

    async def complete(self, model, system, user, max_tokens=4096, temperature=0.2):
        if "orchestrator of an autonomous coding loop" in system:
            self.plan_calls += 1
            # Each call names a different file, so the built output reveals
            # which call's plan actually got executed.
            fname = f"attempt_{self.plan_calls}.py"
            return (f'{{"subtasks": [{{"id": "s1", "title": "app", '
                    f'"instructions": "create {fname}"}}], "notes": "python"}}')
        if "independent reviewer" in system:
            return '{"verdict": "approve", "feedback": ""}'
        if "defensive application-security reviewer" in system:
            return '{"findings": []}'
        # worker: write whichever file this subtask's instructions named
        if "attempt_" in user:
            start = user.index("attempt_")
            fname = user[start:start + len("attempt_1.py")]
            return f"```file:{fname}\nprint('hello')\n```\nsummary"
        return "```file:app.py\nprint('hello')\n```\nsummary"


class RecordingNotifier(Notifier):
    def __init__(self):
        self.events: list[Milestone] = []

    async def send(self, milestone, project, task_id, description, detail=""):
        self.events.append(milestone)


async def test_plan_mode_approve_via_shared_function() -> None:
    """The exact bug: CLI-style approve() on a PLAN_GATE task must requeue to
    'pending' and build it — NOT jump straight to 'approved'/publish."""
    print("\napproval_mode=plan — approve via the shared core function")
    cfg = load()
    cfg.paths.ensure()
    project = cfg.project("project1")
    project.approval_mode = "plan"
    project.require_approval = True

    store = Store(cfg.paths.db)
    store.init()
    gw = CountingPlanGateway()
    notifier = RecordingNotifier()
    runner = TaskRunner(cfg, store, gw, notifier)

    task = Task(description="build something", project_id="project1",
                verify_commands=["python -m compileall -q ."])
    store.add(task)
    await runner.run(store.claim_pending(1)[0])

    paused = store.get(task.id)
    check("pauses at awaiting_approval (plan gate)",
          paused.status == "awaiting_approval", paused.status)
    check("result is marked as a PLAN_GATE pause",
          paused.result.startswith("[PLAN_GATE]"), paused.result[:40])
    check("only ONE plan call so far (not yet built)", gw.plan_calls == 1)

    # This is the exact call cli.py's cmd_approve now makes.
    approved = approve_task(store, cfg, task.id)
    check("approve_task requeues to 'pending', NOT 'approved'",
          approved.status == "pending", approved.status)
    check("result cleared for the rebuild", approved.result == "")

    # Daemon-equivalent: claim_pending picks it up and runs it through to the end.
    claimed = store.claim_pending(1)
    check("requeued task is claimable again", len(claimed) == 1)
    await runner.run(claimed[0])

    final = store.get(task.id)
    check("second pass reaches 'published' (built, not re-paused)",
          final.status == "published", final.status)
    check("the plan gate did not fire a second time",
          "[PLAN_GATE]" not in final.result)

    # --- The fix: the APPROVED plan is the one that actually gets built. ---
    check("leader was called to plan only ONCE (no silent re-plan on resume)",
          gw.plan_calls == 1, f"got {gw.plan_calls}")
    out_dir = cfg.paths.outputs / "project1" / task.id
    published_files = {p.name for p in out_dir.glob("*.py")} if out_dir.exists() else set()
    check("published file matches the FIRST (and only) plan the user saw",
          "attempt_1.py" in published_files, sorted(published_files))

    # The persisted-plan bookkeeping must not leak once the task is terminal.
    check("plan_approved marker cleared after publish",
          task.id not in _plan_approved_ids(cfg))
    pending_plan_file = cfg.paths.home / "plan_pending" / f"{task.id}.json"
    check("persisted plan file cleaned up after publish",
          not pending_plan_file.exists())


async def test_plan_mode_reject() -> None:
    print("\napproval_mode=plan — reject at the plan gate")
    cfg = load()
    project = cfg.project("project1")
    project.approval_mode = "plan"
    store = Store(cfg.paths.db)
    gw = CountingPlanGateway()
    runner = TaskRunner(cfg, store, gw, RecordingNotifier())

    task = Task(description="a task to reject", project_id="project1",
                verify_commands=["python -m compileall -q ."])
    store.add(task)
    await runner.run(store.claim_pending(1)[0])
    paused = store.get(task.id)
    check("paused before reject", paused.status == "awaiting_approval")

    rejected = reject_task(store, task.id, "not what I wanted")
    check("reject sets status to blocked", rejected.status == "blocked")
    check("reason recorded", "not what I wanted" in rejected.result)


async def test_auto_mode_no_gate() -> None:
    print("\napproval_mode=auto — publishes with no human gate")
    cfg = load()
    project = cfg.project("project2")
    project.approval_mode = "auto"
    project.leader, project.worker = "groq-free-leader", "qwen-coder-local"
    store = Store(cfg.paths.db)
    gw = CountingPlanGateway()
    runner = TaskRunner(cfg, store, gw, RecordingNotifier())

    task = Task(description="auto task", project_id="project2",
                verify_commands=["python -m compileall -q ."])
    store.add(task)
    await runner.run(store.claim_pending(1)[0])
    final = store.get(task.id)
    check("auto mode reaches published with no pause", final.status == "published")


async def test_bypass_mode_skips_review() -> None:
    print("\napproval_mode=bypass — skips maker/checker review too")

    class NoReviewGateway(CountingPlanGateway):
        async def complete(self, model, system, user, max_tokens=4096, temperature=0.2):
            if "independent reviewer" in system:
                raise AssertionError("review must NOT be called in bypass mode")
            return await super().complete(model, system, user, max_tokens, temperature)

    cfg = load()
    project = cfg.project("project3")
    project.approval_mode = "bypass"
    project.leader, project.worker = "llama-local", "qwen-coder-local"
    store = Store(cfg.paths.db)
    gw = NoReviewGateway()
    runner = TaskRunner(cfg, store, gw, RecordingNotifier())

    task = Task(description="bypass task", project_id="project3",
                verify_commands=["python -m compileall -q ."])
    store.add(task)
    await runner.run(store.claim_pending(1)[0])
    final = store.get(task.id)
    check("bypass mode reaches published without calling review",
          final.status == "published", final.status)


async def test_rerun_refreshes_stale_verify_commands() -> None:
    """Documented gap, now fixed: a rerun task used to replay whatever
    verify_commands were captured at ORIGINAL submit time, ignoring any
    tightening/fixing of the project's `verify:` list since then. requeue()
    now clears them by default so the rerun uses the project's CURRENT gate.
    """
    print("\nrerun refreshes stale per-task verify_commands")
    cfg = load()
    store = Store(cfg.paths.db)
    store.init()

    task = Task(description="old task", project_id="project1",
               verify_commands=["echo THIS-IS-STALE-AND-WOULD-ALWAYS-PASS"])
    store.add(task)
    task.status = "failed"
    store.update(task)

    store.requeue(task.id)
    refreshed = store.get(task.id)
    check("status reset to pending", refreshed.status == "pending")
    check("stale verify_commands cleared (falls back to project.verify)",
          refreshed.verify_commands == [], refreshed.verify_commands)

    # opt-out still available for callers that want the exact original command
    task2 = Task(description="old task 2", project_id="project1",
                verify_commands=["echo KEEP-ME"])
    store.add(task2)
    task2.status = "failed"
    store.update(task2)
    store.requeue(task2.id, refresh_verify=False)
    kept = store.get(task2.id)
    check("refresh_verify=False preserves the original commands",
          kept.verify_commands == ["echo KEEP-ME"], kept.verify_commands)


async def test_legacy_bool_backcompat() -> None:
    print("\nlegacy require_approval bool still honored")
    from loopeng.models import ProjectConfig
    p = ProjectConfig(id="x", name="x", leader="a", worker="b",
                      require_approval=False)
    check("require_approval=False derives approval_mode='auto'",
          p.approval_mode == "auto", p.approval_mode)
    p2 = ProjectConfig(id="y", name="y", leader="a", worker="b",
                       require_approval=True)
    check("require_approval=True derives approval_mode='required'",
          p2.approval_mode == "required", p2.approval_mode)


async def main() -> int:
    observability.setup(load().paths.logs)
    await test_plan_mode_approve_via_shared_function()
    await test_plan_mode_reject()
    await test_auto_mode_no_gate()
    await test_bypass_mode_skips_review()
    await test_rerun_refreshes_stale_verify_commands()
    await test_legacy_bool_backcompat()
    print()
    if FAILURES:
        print(f"FAILED ({len(FAILURES)}):")
        for f in FAILURES:
            print("  -", f)
        return 1
    print("ALL APPROVAL-MODE TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
