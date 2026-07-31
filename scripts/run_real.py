"""Run ONE real task through the full pipeline against a live local model.

Points the gateway directly at Ollama's OpenAI-compatible endpoint (no LiteLLM
proxy needed for this demo) and uses a local model as both leader and worker.
Proves the whole engine works end-to-end with a real model, $0, offline.

Usage:
    python -m scripts.run_real "your task" [--model qwen2.5-coder:1.5b] [--approve]
"""

from __future__ import annotations

import argparse
import asyncio
import os

# Point the gateway at Ollama BEFORE loading config.
os.environ.setdefault("GATEWAY_BASE_URL", "http://localhost:11434/v1")
os.environ.setdefault("LITELLM_MASTER_KEY", "ollama")
os.environ.setdefault("LOOP_HOME", "./data_real")

from loopeng import observability
from loopeng.config import load
from loopeng.gateway import build_gateway
from loopeng.loop import TaskRunner
from loopeng.notify.console import ConsoleNotifier
from loopeng.models import Task
from loopeng.state import Store


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("task")
    ap.add_argument("--model", default="qwen2.5-coder:1.5b")
    ap.add_argument("--project", default="project1")
    ap.add_argument("--verify", action="append")
    args = ap.parse_args()

    cfg = load()
    cfg.paths.ensure()
    observability.setup(cfg.paths.logs)

    # Use the real local model as leader + worker + security reviewer for the demo.
    proj = cfg.project(args.project)
    proj.leader = args.model
    proj.worker = args.model
    proj.worker_concurrency = 1          # one small CPU model at a time
    proj.require_approval = False        # auto-publish so we see the output now
    cfg.security.reviewer_model = args.model
    # A 1.5B model is a noisy security REVIEWER (hallucinates HIGH findings), so
    # for this local demo only real CRITICALs block. In production the security
    # agent uses a capable model and the default "high" threshold stands.
    cfg.security.block_severity = "critical"

    store = Store(cfg.paths.db)
    store.init()
    gateway = build_gateway(cfg.gateway)
    runner = TaskRunner(cfg, store, gateway, ConsoleNotifier())

    task = Task(description=args.task, project_id=args.project,
                verify_commands=args.verify or [])
    store.add(task)
    print(f"\n>>> Running task {task.id} on model '{args.model}' "
          f"(leader+worker). This is a real model on CPU — be patient.\n")

    claimed = store.claim_pending(1)
    await runner.run(claimed[0])
    await gateway.aclose()

    final = store.get(task.id)
    print(f"\n=== RESULT: {final.status} ===")
    print(final.result[:1500])

    out = cfg.paths.outputs / args.project / task.id
    if out.exists():
        print(f"\n=== PUBLISHED FILES ({out}) ===")
        for f in sorted(out.rglob("*")):
            if f.is_file():
                print(f"\n----- {f.relative_to(out).as_posix()} -----")
                print(f.read_text(encoding="utf-8", errors="replace")[:1200])
    return 0 if final.status == "published" else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
