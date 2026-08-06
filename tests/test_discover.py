"""Offline tests for the discovery seam (DISCOVER step of the outer engine).

Covers the queue source (claim pending) and the roadmap's external source:
GitHub issues -> tasks, with stable ids that dedupe across heartbeats, PRs
ignored, and a broken source failing safe (never crashing the heartbeat).

Run: python -m tests.test_discover
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="loop_discover_test_")
os.environ["LOOP_HOME"] = _TMP
os.environ.setdefault("LOOP_CONFIG_DIR",
                      str(Path(__file__).resolve().parent.parent / "config"))

FAILURES: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        print(f"  [OK ] {name}")
    else:
        FAILURES.append(f"{name} {detail}")
        print(f"  [FAIL] {name} {detail}")


def main() -> int:
    from loopeng.discover import GitHubIssuesSource, QueueSource
    from loopeng.state import Store

    store = Store(Path(_TMP) / "state.db")
    store.init()

    # seed two pending tasks in the queue
    from loopeng.models import Task
    store.add(Task(description="queued task A", project_id="project1"))
    store.add(Task(description="queued task B", project_id="project1"))

    print("\nQueue source")
    claimed = QueueSource(store).discover(10)
    check("claims the pending queue tasks",
          [t.id for t in claimed] and all(t.status == "planning" for t in claimed))
    check("queue exhausted after claim", QueueSource(store).discover(10) == [])

    print("\nGitHub issues source")
    issues = [
        {"number": 7, "title": "Fix the dashboard gap", "body": "Sidebar\nhas a dead zone."},
        {"number": 8, "title": "Add sign-in", "body": "Username + password."},
        {"number": 9, "title": "A pull request", "body": "not a task",
         "pull_request": {"url": "https://example.com/pr"}},
    ]
    src = GitHubIssuesSource(store, repo="Mohamed-Syed/looper",
                             project="project1", loop="swarm",
                             fetch=lambda repo, token, limit: issues)
    first = src.discover(10)
    check("imports open issues as tasks", len(first) == 2, len(first))
    check("stable gh-<number> ids", sorted(t.id for t in first) == ["gh-7", "gh-8"])
    check("PRs are ignored", all(t.id != "gh-9" for t in first))
    check("description carries title + body",
          "dashboard gap" in first[0].description
          and "dead zone" in first[0].description)
    check("configured project + loop applied",
          all(t.project_id == "project1" and t.loop == "swarm" for t in first))

    again = src.discover(10)
    check("already-imported issues are deduped (any status)",
          again == [], [t.id for t in again])

    # a second store: same issue numbers -> same ids, still deduped
    store2 = Store(Path(_TMP) / "state2.db")
    store2.init()
    src2 = GitHubIssuesSource(store2, repo="Mohamed-Syed/looper",
                              fetch=lambda repo, token, limit: issues)
    first2 = src2.discover(10)
    check("fresh store imports the same issues", len(first2) == 2)
    src2.discover(10)
    check("idempotent across heartbeats", len(store2.claim_pending(10)) == 2)

    # broken upstream -> safe empty result
    broken = GitHubIssuesSource(store2, repo="Mohamed-Syed/looper",
                                fetch=lambda repo, token, limit: (_ for _ in ()).throw(RuntimeError("boom")))
    check("broken source fails safe (returns [])", broken.discover(5) == [])

    print()
    if FAILURES:
        print(f"FAILED ({len(FAILURES)}):")
        for f in FAILURES:
            print("  -", f)
        return 1
    print("DISCOVER TEST OK — queue + GitHub issues sources, dedupe, safe failure.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
