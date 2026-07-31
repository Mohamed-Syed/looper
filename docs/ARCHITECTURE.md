# Architecture

How the system is put together, why each piece exists, and how a task flows
through it. All diagrams are Mermaid — they render on GitHub.

---

## 1. Design principles

| Principle | How it is enforced |
|---|---|
| **Config over code** | Every model, project and loop parameter lives in `config/*.yaml`. Adding or switching a model never touches code. |
| **Provider agnostic** | The app has **no vendor SDK**. All model access goes through one HTTP gateway interface. Dependencies are `httpx` + `PyYAML`. |
| **Maker ≠ checker** | The agent that writes code never approves it. Workers make; the leader and the security agent check. |
| **Verified, not claimed** | "Done" is a claim until deterministic gates (your tests) prove it. |
| **Human in the loop** | Nothing is published without explicit approval (configurable per project). |
| **Horizontal by default** | Projects are files, not code branches. Add project N by adding a YAML file. |

---

## 2. System overview

```mermaid
flowchart TB
    subgraph Control["Control surface"]
        CLI["CLI — cli.py<br/>submit · status · approve · reject"]
    end

    subgraph Core["Orchestrator"]
        Q[("Task queue<br/>SQLite — state.py")]
        D["Daemon — daemon.py<br/>heartbeat, discovery, dispatch"]
        R["TaskRunner — loop.py<br/>the 6-stage pipeline"]
    end

    subgraph Agents["Agents (all provider-agnostic)"]
        L["Leader<br/>plans + reviews"]
        W["Workers ×N<br/>write code"]
        S["Security agent<br/>Semgrep · Bandit · LLM"]
    end

    GW["Model Gateway — gateway/<br/>one OpenAI-compatible endpoint"]

    subgraph Models["Model providers — chosen in config"]
        LOC["Local — Ollama"]
        FREE["Free tiers — Groq, Gemini"]
        PAID["Paid APIs — Claude, GPT, Gemini"]
    end

    subgraph Out["Durable outputs"]
        ART["data/outputs/&lt;project&gt;/&lt;task&gt;"]
        MEM["data/memory/&lt;project&gt;.md"]
        LOG["data/logs/*.jsonl"]
        NOTE["Notifications<br/>Telegram · ntfy · console"]
    end

    CLI --> Q --> D --> R
    R --> L & W & S
    L & W & S --> GW
    GW --> LOC & FREE & PAID
    R --> ART & MEM & LOG & NOTE
```

---

## 3. The loop

Two nested loops. The **outer engine** runs forever; the **inner pipeline**
processes one task.

```mermaid
flowchart LR
    subgraph Outer["OUTER — runs continuously"]
        DIS["DISCOVER<br/>find next task"]
        REM["REMEMBER<br/>persist outcome"]
        DEC["DECIDE<br/>loop or wait"]
    end

    subgraph Inner["INNER — per task"]
        P["1 PLAN<br/>leader"]
        B["2 BUILD<br/>workers ×N"]
        V["3 VERIFY<br/>your tests"]
        SEC["4 SECURITY<br/>scan"]
        REV["5 REVIEW<br/>leader"]
        APP["6 APPROVAL<br/>human"]
        PUB["7 PUBLISH"]
    end

    DIS --> P --> B --> V --> SEC --> REV --> APP --> PUB --> REM --> DEC --> DIS
    V -. fail .-> B
    SEC -. blocked .-> B
    REV -. revise .-> B
    APP -. reject .-> REM
```

Failed gates loop back to a consolidated **fix pass** (bounded by
`max_attempts`, default 3) rather than failing the task outright.

### Task lifecycle

```
pending → planning → working → verifying → securing → reviewing
        → awaiting_approval → approved → publishing → published
                                                     ↘ failed | blocked
```

`awaiting_approval` and `approved` are **paused** states: they survive daemon
restarts and are never auto-requeued.

---

## 4. Components

| Component | File | Responsibility |
|---|---|---|
| CLI | `cli.py` | Queue tasks, inspect state, approve/reject. |
| Daemon | `loopeng/daemon.py` | Outer engine: heartbeat, discovery, bounded dispatch, graceful shutdown. |
| TaskRunner | `loopeng/loop.py` | Inner pipeline, gate orchestration, fix loops, milestone emission. |
| Discovery | `loopeng/discover.py` | `DiscoverySource` interface + queue implementation. Seam for future sources (schedules, webhooks, issue trackers). |
| Memory | `loopeng/memory.py` | Bounded per-project notes; fed into the leader's planning prompt. |
| State | `loopeng/state.py` | SQLite task store + human-readable `STATE.md` mirror. |
| Gateway | `loopeng/gateway/` | The only place models are called. `Gateway` ABC + OpenAI-compatible HTTP client. |
| Leader | `loopeng/agents/leader.py` | Decomposes tasks; independently reviews results. Degrades gracefully on unparseable model JSON. |
| Worker | `loopeng/agents/worker.py` | Emits complete files. Never executes anything. |
| Security agent | `loopeng/agents/security.py` | Semgrep + Bandit + LLM review; fails **closed**. |
| Harness | `loopeng/harness/` | `executor.py` (sandboxed commands), `files.py` (safe file I/O), `verify.py` (test gate). |
| Notifier | `loopeng/notify/` | Milestone push; falls back to console so a milestone is never lost. |
| Observability | `loopeng/observability.py` | JSONL traces + stdout logging. |

---

## 5. Model configuration

The **entire** model layer is `config/litellm.yaml`. Agents reference an alias;
the gateway resolves it.

```mermaid
flowchart LR
    A["project1.yaml<br/>leader: claude-leader"] --> B["litellm.yaml<br/>alias → provider + model"]
    B --> C["Provider API<br/>or local Ollama"]
    B -. "on error / rate limit" .-> D["fallback chain<br/>paid → free → local"]
```

Switching a project's leader is a one-line change:

```yaml
# config/projects/project1.yaml
leader: gpt-leader        # was claude-leader — no code change, no rebuild
```

---

## 6. Project isolation

Each project is a YAML file with its own leader, worker, concurrency,
verification commands and approval policy. At runtime each gets its own
namespace under `data/`:

```
data/
├── state.db                       # shared queue, rows tagged by project_id
├── workspaces/<project>/<task>/   # scratch build area
├── outputs/<project>/<task>/      # published artifacts
├── memory/<project>.md            # per-project learning
└── logs/<date>.jsonl              # traces
```

There is no hard-coded limit on the number of projects, agents or workflows.

---

## 7. Deliberate non-goals (current state)

Stated plainly so nobody is surprised:

- **No persistent codebase editing yet.** Each task starts from an empty
  workspace. The platform generates projects; it does not yet clone, modify and
  maintain an existing repository. This is the single biggest functional gap.
- **No autonomous task generation.** `DiscoverySource` exists, but the engine
  will not invent its own work — an opt-in decision to avoid runaway loops.
- **No web console.** Management is CLI plus files.
- **No ETA/progress estimation.** Completion is signalled by notification, not
  predicted in advance.

See the roadmap in [`ENTERPRISE_PLAN_AUTONOMOUS_AI.md`](ENTERPRISE_PLAN_AUTONOMOUS_AI.md).
