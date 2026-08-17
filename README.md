<div align="center">

# Looper

**An open-source Loop Engineering platform. AI agents plan, build, test, and
secure your code — you approve before anything ships.**

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![Dependencies: 2](https://img.shields.io/badge/core%20deps-httpx%20%2B%20PyYAML-green.svg)](requirements.txt)
[![Bandit: high 0](https://img.shields.io/badge/bandit-high%200%2Fmedium%201-brightgreen.svg)](SECURITY.md)
[![CI](https://img.shields.io/github/actions/workflow/status/Mohamed-Syed/looper/ci.yml?branch=main&label=CI&logo=github)](.github/workflows/ci.yml)
[![gitleaks](https://img.shields.io/badge/secret%20scan-gitleaks%20passing-brightgreen.svg)](.github/workflows/ci.yml)

</div>

---

## Why this exists (and who built it)

I'm an infrastructure and systems engineer. My background is servers, networks,
and platforms — not software development. I can't sit down and write a complex
application from scratch by hand, and I won't pretend otherwise.

What I *can* do is learn, every day, how to work with AI — and Looper is the
proof of that. I didn't write this software by hand; I built it **with** AI. I
made the architectural decisions, tested it, caught the bugs, and steered it;
the AI wrote the code under that direction. That is the entire point of the
tool, and the entire reason I'm sharing it.

I'm publishing it openly because I think many engineers are where I am: the
ground is shifting under all of us, and the way to stay useful in this new era
isn't to pretend we can suddenly all write software — it's to get genuinely good
at building **real things with AI**. Looper is one honest example of what that
looks like.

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

## Web console

Prefer a browser to the CLI? Looper ships a full web console — an enterprise
dashboard that exposes every capability above (submit, live status, the approval
gate, per-project memory, the model registry + provider keys, live agent
monitoring with charts, the knowledge graph, and a voice-enabled CEO agent)
and runs the autonomous engine **in-process**, so you start/stop it with a
button. Each task also exposes an **execution-loop selector** — pick how a task
is orchestrated (linear pipeline by default, or plan-then-review, swarm,
supervisor reflections, or progressive refinement).

```bash
pip install -r requirements.txt -r requirements-web.txt
python -m webapp                       # http://localhost:8080
```

**Stable address, port & reaching it from other devices.** The console's port
is fixed at **8080**. By default it binds **`127.0.0.1` only** — that URL
(`http://127.0.0.1:8080`) never changes and always works on this laptop. To also
reach it from other devices on your network, use the included launchers, which
bind **`0.0.0.0:8080`**:

```bash
./start-console.sh      # git-bash / WSL: binds 0.0.0.0:8080
# or double-click start-console.cmd on Windows
./show-ip.cmd           # prints your current LAN IP to open it from elsewhere
```

The LAN address (e.g. `http://192.168.1.210:8080`) is assigned by your
router's DHCP and **can change when you reconnect or switch networks** — that is
the address that "keeps changing". Three ways to make it permanent:
1. **Laptop only (always stable):** use `http://127.0.0.1:8080` — never changes.
2. **Router reservation (stable on one home network):** in your router set a
   DHCP reservation for this laptop so its LAN IP never changes there.
3. **Truly static across all networks (needs admin, one-time):** add a permanent
   loopback-alias IP and bind the console to it, run once as Administrator:
   ```
   netsh interface ipv4 add address name="Loopback" address=192.168.50.10 mask=255.255.255.0
   set WEB_HOST=192.168.50.10   &   set WEB_PORT=8080   &   .venv\Scripts\python.exe -m webapp
   ```
   then open `http://192.168.50.10:8080` — an IP that never changes on this
   laptop regardless of Wi-Fi/DHCP.

> **Security note:** binding `0.0.0.0` exposes the console on your current
> network. Looper has **no built-in authentication**, so only do this on a
> trusted network. `python -m webapp` (localhost-only) is the safe default.

Or bring up the whole stack (Ollama + LiteLLM gateway + console) under Docker /
WSL2:

```bash
cd deploy && docker compose -f docker-compose.web.yml up -d --build
# then: open http://localhost:8080
```

The backend is FastAPI (REST + a WebSocket live feed); the front end is a
dependency-free ES-module SPA (no build step). It reuses the exact same
`loopeng` core as the CLI, so both share one queue and one state DB. API-key
values are never exposed by the UI — only whether each key's env var is set.

> The console has **no authentication** and is intended for localhost or a
> trusted network. Add an auth layer before exposing it publicly.

## Switching models

The entire model layer is one file, [`config/litellm.yaml`](config/litellm.yaml).
To change who leads a project:

```yaml
# config/projects/project1.yaml
leader: deepseek-v4-pro      # or claude-leader | gpt-leader | gemini-leader | local
worker: deepseek-v4-flash    # sub-agents / workers
require_approval: true
```

No code change. No rebuild. New model released next year? Add one entry to the
registry — the application never learns its name.

The **primary stack (2026-08-06)** is DeepSeek V4: **V4 Pro** leads the CEO
agent and every project leader (deep reasoning, 1M context); **V4 Flash** is
the fast, cheap default worker / sub-agent. Legacy OpenRouter/Claude/GPT/Gemini
aliases are retained and selectable per project.

## Three isolated projects out of the box

| Project | Leader | Worker | Isolation |
|---|---|---|---|
| `project1` | `deepseek-v4-pro` | `deepseek-v4-flash` | own queue namespace, workspaces, outputs, memory |
| `project2` | `deepseek-v4-pro` | `deepseek-v4-flash` | independent config, concurrency, verify commands |
| `project3` | `deepseek-v4-pro` | `deepseek-v4-flash` | independent config |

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

Each task gets an isolated clone on its own branch (`looper/task-<id>`),
so tasks run in parallel safely. **Only the files the agents actually wrote are
committed** — build artifacts and test caches never reach your PR. The token is
passed per-command and never written to disk. Details in
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md#7-repository-backed-projects-persistent-codebase-editing).

## What it honestly can — and can't — do

Out of the box, Looper runs on **free, open-source models** (via Ollama), so it
costs nothing and works fully offline. Those models are capable, but they have
real limits, and I'd rather be straight about them:

- They handle **small, well-scoped tasks reliably** — I've watched Looper clone a
  real repository, edit a file, and open a real pull request end to end.
- They **struggle with large, multi-file features**, and the smaller models can
  be unreliable (weaker on complex code, occasional false security flags).
- On a CPU-only laptop they are **slow**.

So with free models, Looper is best understood as a **capable assistant for
focused changes** — not something that builds a finished product on its own.

## Making it build real software: plug in a paid model

Looper is model-agnostic by design — every model is **one line of configuration,
with no code change**. Swap the free local model for a frontier model (Claude,
GPT, or Gemini) and the capability jumps sharply:

```yaml
# config/projects/<your-project>.yaml
leader: claude-leader     # instead of llama-local
```

With a strong paid model as the leader, Looper can take on substantially larger
work — planning and building real features across a real codebase, **one task at
a time, opening a pull request each time for you to review and approve.**

It stays incremental and human-in-the-loop on purpose. This is **not** "one
prompt, finished app" — it's "describe a task, get a reviewed, tested,
security-scanned pull request." That is how you keep control and actually trust
what ships. The path is simple: **free to learn and prototype, paid to build for
real.**

## Other honest limitations

Stated plainly, because a README that oversells is useless:

- **Workers re-emit whole files, not patches.** That is reliable but
  context-expensive on very large files, and a project targets one repository.
- **It executes model-generated code** when running your tests. Read
  [`SECURITY.md`](SECURITY.md) and prefer a container for anything untrusted.
- **No completion-time estimates.** You learn a task finished from a
  notification or the console's Monitor view.

## Requirements

- Python 3.11+
- Optional: [Ollama](https://ollama.com) for free local models
- Optional: `semgrep` and `bandit` for the static half of the security gate
- Optional: Docker, for the containerised stack in [`deploy/`](deploy/)

## License

[MIT](LICENSE)
