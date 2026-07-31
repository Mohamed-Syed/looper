<div align="center">

# Autonomous AI

**A provider-agnostic, multi-agent orchestration platform that plans, builds, tests,
security-scans and reviews code — then waits for your approval before shipping.**

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![Dependencies: 2](https://img.shields.io/badge/dependencies-httpx%20%2B%20PyYAML-green.svg)](requirements.txt)
[![Bandit: 0 findings](https://img.shields.io/badge/bandit-0%20findings-brightgreen.svg)](SECURITY.md)

</div>

---

## What it is

You queue a task. A **leader** model plans it, **worker** models build it in
parallel, your **tests** must pass, a **security agent** scans it, the leader
**reviews** it — and then it stops and asks **you** before publishing anything.

The whole thing runs on one machine, works fully offline with local models, and
**never hardcodes a model**: which AI leads each project is a line of YAML.

```mermaid
flowchart LR
    U["You<br/>submit a task"] --> P["PLAN"] --> B["BUILD"] --> V["VERIFY"] --> S["SECURITY"] --> R["REVIEW"] --> A["YOUR APPROVAL"] --> PUB["PUBLISH"]
    V -. fail .-> B
    S -. blocked .-> B
    R -. revise .-> B
```

## Why it is different

| | This platform |
|---|---|
| **Model lock-in** | None. Claude, GPT, Gemini, Groq, or a local Llama — one YAML line, no code change, no vendor SDK. |
| **Trust model** | No agent approves its own work. Makers build; leader and security agent check; a human gates the release. |
| **"Done"** | Not a claim — your test suite has to pass, and a security scan has to come back clean. |
| **Cost floor** | $0. Runs entirely on local models via Ollama, offline. Paid APIs are optional. |
| **Dependencies** | Two: `httpx` and `PyYAML`. |
| **Scale** | Projects are files. Add project N by adding a YAML file — no architectural limit. |

## Quick start

```bash
# 1. Install (two dependencies)
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 2. Prove the whole pipeline offline — mock models, no tokens, no network
python -m tests.test_pipeline

# 3. Run against a real model, free and offline
#    (install Ollama from https://ollama.com, then:)
ollama pull qwen2.5-coder:7b
python -m scripts.run_real "Create calc.py with add(a,b) and a pytest test for it." \
    --model qwen2.5-coder:7b --verify "python -m pytest -q"
```

That last command is a real end-to-end run: it plans, writes both files, runs
pytest, security-scans, reviews, and publishes to `data/outputs/`.

## Daily use

```bash
python cli.py run                     # start the always-on daemon (Ctrl+C to stop)

python cli.py projects                # list projects and their leader models
python cli.py submit project1 "Build X" --verify "pytest -q"
python cli.py status                  # what is queued / running / waiting
python cli.py show <task_id>          # full record for one task

python cli.py approve <task_id>       # release it
python cli.py reject  <task_id> --reason "..."
```

You act exactly twice: **submit** at the start, **approve** at the end.
Everything between is automatic. *(No daemon running = nothing runs; tasks
simply wait in the queue.)*

## Switching models

The entire model layer is one file, [`config/litellm.yaml`](config/litellm.yaml).
To change who leads a project:

```yaml
# config/projects/project1.yaml
leader: gpt-leader        # or claude-leader | gemini-leader | groq-free-leader | llama-local
worker: qwen-coder-local
require_approval: true
```

No code change. No rebuild. New model released next year? Add one entry to the
registry — the application never learns its name.

## Three isolated projects out of the box

| Project | Leader | Isolation |
|---|---|---|
| `project1` | `claude-leader` | own queue namespace, workspaces, outputs, memory |
| `project2` | `groq-free-leader` | independent leader, concurrency, verify commands |
| `project3` | `llama-local` | fully offline |

Add a fourth by copying a YAML file.

## Notifications

Milestone push so you know when to act — **task completed**, **ready for
review**, **ready to publish (approval needed)**, **build failed**, **agent needs
attention**. Channels: **Telegram**, **ntfy**, or **console** (default, zero
config). Remote failures fall back to console so a milestone is never lost.

## Documentation

| Document | Contents |
|---|---|
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | Design principles, component map, sequence and loop diagrams, project isolation, explicit non-goals |
| [`docs/ENTERPRISE_PLAN_AUTONOMOUS_AI.md`](docs/ENTERPRISE_PLAN_AUTONOMOUS_AI.md) | Full design record: locked decisions, rationale, implementation log, roadmap, cost analysis |
| [`SECURITY.md`](SECURITY.md) | Threat model, isolation guidance, audit results, disclosure policy |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | Setup, conventions, how to add a model/project/notifier |

## Working on a real repository

Point a project at a git repository and the pipeline stops generating into an
empty folder — it **checks the repo out, edits the existing code, runs your real
test suite, reviews the diff, and opens a pull request** once you approve.

```yaml
# config/projects/project4.yaml
repository:
  url: https://github.com/OWNER/REPO
  base_branch: main
  publish: pull_request      # or "branch" to push without a PR
  token_env: GITHUB_TOKEN
verify:
  - "python -m pytest -q"
require_approval: true
```

```bash
python cli.py repo-check project4        # verify token + push permission first
python cli.py submit project4 "Add rate limiting to the API client" \
    --verify "python -m pytest -q"
python cli.py approve <task_id>          # → branch pushed, PR opened
```

Each task gets an isolated clone on its own branch (`autonomous-ai/task-<id>`),
so tasks run in parallel safely. **Only the files the agents actually wrote are
committed** — build artifacts and test caches never reach your PR. The token is
passed per-command and never written to disk. Details in
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md#7-repository-backed-projects-persistent-codebase-editing).

## Honest limitations

Stated plainly, because a README that oversells is useless:

- **Workers re-emit whole files, not patches.** That is reliable but
  context-expensive on very large files, and a project targets one repository.
- **Small local models are weak.** A 1.5B model fails multi-file tasks and
  hallucinates security findings. 7B is the realistic local floor; frontier APIs
  are considerably better. The gateway makes swapping trivial — that is the point.
- **It executes model-generated code** when running your tests. Read
  [`SECURITY.md`](SECURITY.md) and prefer a container for anything untrusted.
- **No web console and no completion-time estimates.** Management is CLI + files;
  you learn a task finished from a notification.

## Requirements

- Python 3.11+
- Optional: [Ollama](https://ollama.com) for free local models
- Optional: `semgrep` and `bandit` for the static half of the security gate
- Optional: Docker, for the containerised stack in [`deploy/`](deploy/)

## License

[MIT](LICENSE)
