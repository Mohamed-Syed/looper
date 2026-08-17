"""Offline end-to-end test of repo-backed tasks (Milestone B).

Creates a REAL local git repository, points a project at it, and runs the full
pipeline with a mock gateway. Proves: checkout onto a task branch, editing
existing files, diff generation, and push back to the origin — with no network,
no tokens and no GitHub.

Run: python -m tests.test_repo_pipeline
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="loop_repo_test_"))
os.environ["LOOP_HOME"] = str(_TMP / "data")
os.environ.setdefault("LOOP_CONFIG_DIR",
                      str(Path(__file__).resolve().parent.parent / "config"))

from loopeng import observability
from loopeng.config import load
from loopeng.gateway.base import Gateway
from loopeng.loop import TaskRunner
from loopeng.models import Milestone, RepoConfig, Task
from loopeng.notify.base import Notifier
from loopeng.repo import Repository
from loopeng.state import Store


def _git(args, cwd):
    subprocess.run(["git", *args], cwd=str(cwd), check=True,
                   capture_output=True)


def make_origin_repo() -> Path:
    """A bare 'remote' plus an initial commit containing app.py."""
    work = _TMP / "seed"
    work.mkdir(parents=True)
    (work / "app.py").write_text("VERSION = '1.0'\n\n\ndef greet():\n"
                                 "    return 'hello'\n", encoding="utf-8")
    (work / "README.md").write_text("# demo\n", encoding="utf-8")
    _git(["init", "-q", "-b", "main"], work)
    _git(["config", "user.email", "t@example.com"], work)
    _git(["config", "user.name", "t"], work)
    _git(["add", "-A"], work)
    _git(["commit", "-q", "-m", "initial"], work)

    bare = _TMP / "origin.git"
    _git(["clone", "-q", "--bare", str(work), str(bare)], _TMP)
    return bare


class MockGateway(Gateway):
    """Leader plans one subtask; worker edits the EXISTING file."""

    def __init__(self):
        self.saw_existing_code = False

    async def complete(self, model, system, user, max_tokens=4096,
                       temperature=0.2):
        if "orchestrator of an autonomous coding loop" in system:
            # the leader must have been shown the real repo contents
            if "VERSION = '1.0'" in user or "app.py" in user:
                self.saw_existing_code = True
            return ('{"subtasks":[{"id":"s1","title":"bump",'
                    '"instructions":"edit app.py"}],"notes":"python"}')
        if "independent reviewer" in system:
            return '{"verdict":"approve","feedback":""}'
        if "defensive application-security reviewer" in system:
            return '{"findings":[]}'
        # worker: modify the existing file rather than recreate the project
        return ("```file:app.py\nVERSION = '2.0'\n\n\ndef greet():\n"
                "    return 'hello world'\n```")


class RecordingNotifier(Notifier):
    def __init__(self):
        self.events: list[Milestone] = []

    async def send(self, milestone, project, task_id, description, detail=""):
        self.events.append(milestone)


async def main() -> int:
    origin = make_origin_repo()

    cfg = load()
    cfg.paths.ensure()
    observability.setup(cfg.paths.logs)

    # Repo-backed project pointed at the local bare repo. publish="branch"
    # keeps the test entirely offline (no GitHub API).
    project = cfg.project("project1")
    project.repository = RepoConfig(
        url=str(origin), base_branch="main", publish="branch",
        branch_prefix="test/task-")
    project.require_approval = False
    project.approval_mode = "auto"   # pin — sample config may say "bypass"
    project.worker_concurrency = 1

    store = Store(cfg.paths.db)
    store.init()
    gw = MockGateway()
    notifier = RecordingNotifier()
    runner = TaskRunner(cfg, store, gw, notifier)

    task = Task(description="Bump VERSION to 2.0 and update greet()",
                project_id="project1",
                verify_commands=["python -m compileall -q ."])
    store.add(task)
    claimed = store.claim_pending(1)
    await runner.run(claimed[0])

    final = store.get(task.id)
    assert final.status == "published", f"expected published, got {final.status}: {final.result}"
    assert gw.saw_existing_code, "leader was NOT shown the existing codebase"

    # the change must exist on the pushed branch in origin
    out = subprocess.run(["git", "--git-dir", str(origin), "log", "--all",
                          "--oneline"], capture_output=True, text=True).stdout
    assert "Bump VERSION" in out, f"commit not pushed to origin:\n{out}"

    branches = subprocess.run(["git", "--git-dir", str(origin), "branch",
                               "--list", "test/task-*"],
                              capture_output=True, text=True).stdout
    assert task.id in branches, f"task branch missing in origin:\n{branches}"

    # the edited file must contain the worker's change, and history is preserved
    show = subprocess.run(["git", "--git-dir", str(origin), "show",
                           f"test/task-{task.id}:app.py"],
                          capture_output=True, text=True).stdout
    assert "VERSION = '2.0'" in show, f"file not updated:\n{show}"
    readme = subprocess.run(["git", "--git-dir", str(origin), "show",
                             f"test/task-{task.id}:README.md"],
                            capture_output=True, text=True)
    assert readme.returncode == 0, "unrelated file was lost — repo not preserved"

    # Build artifacts (__pycache__ etc.) must NOT be committed into the repo.
    changed = subprocess.run(
        ["git", "--git-dir", str(origin), "diff", "--name-only", "main",
         f"test/task-{task.id}"], capture_output=True, text=True).stdout.split()
    assert changed == ["app.py"], (
        f"expected only app.py to change, got {changed} — build artifacts leaked")

    assert Milestone.TASK_COMPLETED == notifier.events[-1], notifier.events

    # ---- second task: exercise the HUMAN APPROVAL pause/resume on a repo ----
    project.require_approval = True
    project.approval_mode = "required"   # pin — sample config may say "bypass"
    task2 = Task(description="Second change requiring approval",
                 project_id="project1",
                 verify_commands=["python -m compileall -q ."])
    store.add(task2)
    await runner.run(store.claim_pending(1)[0])

    paused = store.get(task2.id)
    assert paused.status == "awaiting_approval", paused.status
    # nothing may reach origin before approval
    pre = subprocess.run(["git", "--git-dir", str(origin), "branch", "--list",
                          f"test/task-{task2.id}"],
                         capture_output=True, text=True).stdout
    assert not pre.strip(), "branch pushed BEFORE approval — gate bypassed"

    paused.status = "approved"
    store.update(paused)
    approved = store.claim_approved(5)
    await runner.publish_approved(approved[0])

    final2 = store.get(task2.id)
    assert final2.status == "published", f"{final2.status}: {final2.result}"
    post = subprocess.run(["git", "--git-dir", str(origin), "branch", "--list",
                           f"test/task-{task2.id}"],
                          capture_output=True, text=True).stdout
    assert post.strip(), "branch missing after approval"
    changed2 = subprocess.run(
        ["git", "--git-dir", str(origin), "diff", "--name-only", "main",
         f"test/task-{task2.id}"], capture_output=True, text=True).stdout.split()
    assert changed2 == ["app.py"], f"artifacts leaked on resume: {changed2}"

    print("REPO PIPELINE TEST OK — cloned, edited existing file, pushed clean "
          "branch (only app.py changed), preserved unrelated files, and the "
          "approval gate blocked the push until approved")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
