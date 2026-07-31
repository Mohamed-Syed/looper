#!/usr/bin/env python3
"""CLI for Looper — an open-source Loop Engineering platform.

  python cli.py run                                   # start the always-on daemon
  python cli.py projects                              # list configured projects + leaders
  python cli.py submit project1 "build X" --verify "pytest -q"
  python cli.py status                                # queue overview
  python cli.py show <task_id>                        # full task record
"""

import argparse
import sys

from loopeng.config import load
from loopeng.models import Task
from loopeng.state import Store


def _store() -> Store:
    cfg = load()
    cfg.paths.ensure()
    store = Store(cfg.paths.db)
    store.init()
    return store


def cmd_run(_args) -> None:
    from loopeng.daemon import main
    main()


def cmd_projects(_args) -> None:
    cfg = load()
    if not cfg.projects:
        print("no projects configured in config/projects/")
        return
    for pid, p in sorted(cfg.projects.items()):
        target = p.repository.url if p.repository else "(greenfield)"
        print(f"{pid:>10}  leader={p.leader:<20} worker={p.worker:<18} "
              f"concurrency={p.worker_concurrency}  repo={target}")


def cmd_repo_check(args) -> None:
    """Pre-flight a repo-backed project: token, permissions, git reachability."""
    import asyncio
    import os

    cfg = load()
    if args.project not in cfg.projects:
        print(f"unknown project '{args.project}'. Known: {sorted(cfg.projects)}",
              file=sys.stderr)
        sys.exit(1)
    project = cfg.project(args.project)
    if not project.repository:
        print(f"{args.project} is a greenfield project (no repository block)")
        return

    rc = project.repository
    token = os.environ.get(rc.token_env, "")
    print(f"project    : {args.project}")
    print(f"repository : {rc.url}")
    print(f"base branch: {rc.base_branch}")
    print(f"publish    : {rc.publish}")
    print(f"token env  : {rc.token_env} = "
          f"{'set (' + str(len(token)) + ' chars)' if token else 'NOT SET'}")
    if not token:
        print("\nFAIL: no token. Export it, e.g.:")
        print(f"  export {rc.token_env}=ghp_xxx")
        sys.exit(1)

    async def check():
        from loopeng.integrations import GitHubClient
        gh = GitHubClient(token)
        try:
            return await gh.verify_access(rc.url)
        finally:
            await gh.aclose()

    ok, detail = asyncio.run(check())
    print(f"\naccess     : {'OK' if ok else 'FAIL'} — {detail}")
    if not ok:
        sys.exit(1)
    print("\nReady. Submit work with:")
    print(f'  python cli.py submit {args.project} "your task" '
          f'--verify "<test command>"')


def cmd_submit(args) -> None:
    cfg = load()
    if args.project not in cfg.projects:
        print(f"unknown project '{args.project}'. Known: "
              f"{sorted(cfg.projects)}", file=sys.stderr)
        sys.exit(1)
    store = _store()
    task = Task(description=args.description, project_id=args.project,
                verify_commands=args.verify or [])
    store.add(task)
    print(f"queued {task.id} -> {args.project}: {args.description[:70]}")


def cmd_status(_args) -> None:
    store = _store()
    counts = store.counts()
    if not counts:
        print("queue is empty")
        return
    for status, n in sorted(counts.items()):
        print(f"{status:>12}: {n}")
    print()
    for t in store.all()[:15]:
        print(f"{t.id}  [{t.project_id}/{t.status:>10}]  "
              f"attempts={t.attempts}  {t.description[:60]}")


def cmd_approve(args) -> None:
    store = _store()
    task = store.get(args.task_id)
    if not task:
        print(f"no task {args.task_id}", file=sys.stderr)
        sys.exit(1)
    if task.status != "awaiting_approval":
        print(f"task {task.id} is '{task.status}', not awaiting approval",
              file=sys.stderr)
        sys.exit(1)
    task.status = "approved"
    store.update(task)
    print(f"approved {task.id} — the daemon will publish it on the next heartbeat")


def cmd_reject(args) -> None:
    store = _store()
    task = store.get(args.task_id)
    if not task:
        print(f"no task {args.task_id}", file=sys.stderr)
        sys.exit(1)
    if task.status != "awaiting_approval":
        print(f"task {task.id} is '{task.status}', not awaiting approval",
              file=sys.stderr)
        sys.exit(1)
    task.status = "blocked"
    task.result = f"rejected by user: {args.reason or 'no reason given'}"
    store.update(task)
    print(f"rejected {task.id} (status: blocked). "
          "Resubmit with changes when ready.")


def cmd_show(args) -> None:
    store = _store()
    task = store.get(args.task_id)
    if not task:
        print(f"no task {args.task_id}", file=sys.stderr)
        sys.exit(1)
    print(f"id:       {task.id}")
    print(f"project:  {task.project_id}")
    print(f"status:   {task.status}")
    print(f"attempts: {task.attempts}")
    print(f"verify:   {task.verify_commands or '(project defaults)'}")
    print(f"task:     {task.description}")
    print(f"\nresult:\n{task.result}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="looper")
    sub = parser.add_subparsers(required=True)

    sub.add_parser("run", help="start the daemon").set_defaults(func=cmd_run)
    sub.add_parser("projects", help="list projects").set_defaults(func=cmd_projects)

    p = sub.add_parser("repo-check",
                       help="verify repo access for a repo-backed project")
    p.add_argument("project")
    p.set_defaults(func=cmd_repo_check)

    p = sub.add_parser("submit", help="queue a task for a project")
    p.add_argument("project", help="project id (see `projects`)")
    p.add_argument("description")
    p.add_argument("--verify", action="append",
                   help="verification command (repeatable)")
    p.set_defaults(func=cmd_submit)

    sub.add_parser("status", help="queue overview").set_defaults(func=cmd_status)

    p = sub.add_parser("approve", help="approve a task waiting for publish")
    p.add_argument("task_id")
    p.set_defaults(func=cmd_approve)

    p = sub.add_parser("reject", help="reject a task waiting for publish")
    p.add_argument("task_id")
    p.add_argument("--reason", default="")
    p.set_defaults(func=cmd_reject)

    p = sub.add_parser("show", help="show one task")
    p.add_argument("task_id")
    p.set_defaults(func=cmd_show)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
