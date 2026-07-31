"""Run ONE real task against a real, repo-backed project — live model, live git,
live GitHub. Exercises the full path: clone -> edit -> verify -> secure ->
review (diff) -> pause for approval -> (on approval) push + open a real PR.

Usage:
    export GITHUB_TOKEN=...
    python -m scripts.run_real_repo <project_id> "task description" \
        [--model qwen2.5-coder:7b] [--approve]

Without --approve the task stops at the human gate, exactly as designed —
run again with --approve (same task id) to publish it.
"""

from __future__ import annotations

import argparse
import asyncio
import os

os.environ.setdefault("GATEWAY_BASE_URL", "http://localhost:11434/v1")
os.environ.setdefault("LITELLM_MASTER_KEY", "ollama")
os.environ.setdefault("LOOP_HOME", "./data_live")

from loopeng import observability
from loopeng.config import load
from loopeng.gateway import build_gateway
from loopeng.loop import TaskRunner
from loopeng.notify.console import ConsoleNotifier
from loopeng.models import Task
from loopeng.state import Store


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("project")
    ap.add_argument("task", nargs="?")
    ap.add_argument("--model", default="qwen2.5-coder:7b")
    ap.add_argument("--verify", action="append")
    ap.add_argument("--approve", help="task id to approve and publish")
    args = ap.parse_args()

    cfg = load()
    cfg.paths.ensure()
    observability.setup(cfg.paths.logs)
    store = Store(cfg.paths.db)
    store.init()
    gateway = build_gateway(cfg.gateway)
    runner = TaskRunner(cfg, store, gateway, ConsoleNotifier())

    if args.approve:
        task = store.get(args.approve)
        if not task:
            print(f"no task {args.approve}")
            return 1
        task.status = "approved"
        store.update(task)
        approved = store.claim_approved(5)
        target = next((t for t in approved if t.id == args.approve), None)
        if not target:
            print(f"task {args.approve} was not in 'approved' state")
            return 1
        await runner.publish_approved(target)
        final = store.get(args.approve)
        print(f"\n=== RESULT: {final.status} ===")
        print(final.result[:2000])
        await gateway.aclose()
        return 0 if final.status == "published" else 1

    proj = cfg.project(args.project)
    proj.leader = args.model
    proj.worker = args.model
    proj.worker_concurrency = 1
    cfg.security.reviewer_model = args.model
    cfg.security.block_severity = "critical"  # small model is a noisy reviewer

    task = Task(description=args.task, project_id=args.project,
                verify_commands=args.verify or [])
    store.add(task)
    print(f"\n>>> Running task {task.id} on '{args.model}' against a REAL repo. "
          f"Be patient on CPU.\n")

    claimed = store.claim_pending(1)
    await runner.run(claimed[0])
    await gateway.aclose()

    final = store.get(task.id)
    print(f"\n=== RESULT: {final.status} ===")
    print(final.result[:2000])
    if final.status == "awaiting_approval":
        print(f"\nTo publish (push branch + open PR):")
        print(f"  python -m scripts.run_real_repo {args.project} --approve {task.id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
