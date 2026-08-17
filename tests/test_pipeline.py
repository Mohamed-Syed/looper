"""Offline integration test — full pipeline with a mock gateway (no tokens, no
network). Proves config loading, provider-agnostic agents, the 6-stage loop,
gates, notifications, and per-project isolation all work together.

Run: python -m tests.test_pipeline
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path

# Isolated temp home + repo config.
_TMP = tempfile.mkdtemp(prefix="loop_test_")
os.environ["LOOP_HOME"] = _TMP
os.environ.setdefault("LOOP_CONFIG_DIR",
                      str(Path(__file__).resolve().parent.parent / "config"))

from loopeng import observability
from loopeng.config import load
from loopeng.gateway.base import Gateway
from loopeng.loop import TaskRunner
from loopeng.models import Milestone, Task
from loopeng.notify.base import Notifier
from loopeng.state import Store


class MockGateway(Gateway):
    """Simulates a leader (plan/review JSON) and a worker (file blocks)."""

    async def complete(self, model, system, user, max_tokens=4096, temperature=0.2):
        if "orchestrator of an autonomous coding loop" in system:
            return ('{"subtasks": [{"id": "s1", "title": "app",'
                    ' "instructions": "create app.py"}], "notes": "python"}')
        if "independent reviewer" in system:
            return '{"verdict": "approve", "feedback": ""}'
        if "defensive application-security reviewer" in system:
            return '{"findings": []}'
        # worker
        return "```file:app.py\nprint('hello from looper')\n```\nsummary"


class RecordingNotifier(Notifier):
    def __init__(self):
        self.events: list[Milestone] = []

    async def send(self, milestone, project, task_id, description, detail=""):
        self.events.append(milestone)


async def main() -> int:
    cfg = load()
    cfg.paths.ensure()
    observability.setup(cfg.paths.logs)
    store = Store(cfg.paths.db)
    store.init()

    # per-project isolation: the three shipped projects exist as independent
    # configs. Use a subset check — a developer may have extra local scratch
    # projects (config/projects/*.local.yaml) loaded alongside the defaults.
    # Note: leaders are intentionally uniform (assistant-leader) across all
    # three as of 2026-08-02 — no longer asserted distinct; that was a prior
    # invariant this project has since deliberately moved away from.
    assert {"project1", "project2", "project3"} <= set(cfg.projects), cfg.projects

    notifier = RecordingNotifier()
    runner = TaskRunner(cfg, store, MockGateway(), notifier)

    # The shipped sample configs are editable user config — project1 may be
    # set to `approval_mode: bypass`. Pin the gate under test explicitly so
    # this test never depends on what the YAML currently says.
    _p1 = cfg.projects["project1"]
    _p1.require_approval = True
    _p1.approval_mode = "required"

    task = Task(description="Build a hello-world script",
                project_id="project1",
                verify_commands=["python -m compileall -q ."])
    store.add(task)
    claimed = store.claim_pending(5)
    assert len(claimed) == 1
    await runner.run(claimed[0])

    # HUMAN APPROVAL GATE: pipeline must pause, not publish
    paused = store.get(task.id)
    assert paused.status == "awaiting_approval", paused.status
    assert Milestone.READY_TO_PUBLISH == notifier.events[-1], notifier.events
    out = cfg.paths.outputs / "project1" / task.id / "app.py"
    assert not out.exists(), "must NOT publish before user approval"

    # restart safety: paused tasks are not requeued
    assert store.recover_stuck() == 0

    # user approves -> daemon claims -> publish
    paused.status = "approved"
    store.update(paused)
    approved = store.claim_approved(10)
    assert len(approved) == 1 and approved[0].status == "publishing"
    await runner.publish_approved(approved[0])

    final = store.get(task.id)
    assert final.status == "published", f"expected published, got {final.status}"
    assert out.exists(), f"missing published artifact: {out}"

    # milestones fired in the expected order
    assert Milestone.READY_FOR_REVIEW in notifier.events
    assert Milestone.READY_TO_PUBLISH in notifier.events
    assert Milestone.TASK_COMPLETED == notifier.events[-1], notifier.events

    # REMEMBER: outcome persisted to project memory, and the leader reads it
    from loopeng.discover import QueueSource
    from loopeng.memory import ProjectMemory
    mem = ProjectMemory(cfg.paths.home / "memory", "project1")
    remembered = mem.read()
    assert task.id in remembered and "published" in remembered, remembered

    # DISCOVER: the pluggable source claims pending tasks from the queue
    task2 = Task(description="second task", project_id="project1")
    store.add(task2)
    discovered = QueueSource(store).discover(5)
    assert any(t.id == task2.id for t in discovered), "discovery source failed"

    store.write_state_md(cfg.paths.state_md)
    assert cfg.paths.state_md.exists()

    print("PIPELINE TEST OK — status=published, milestones:",
          [m.value for m in notifier.events])
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
