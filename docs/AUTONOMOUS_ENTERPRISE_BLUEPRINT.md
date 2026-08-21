# The Autonomous Enterprise — Blueprint

> **Status:** BLUEPRINT ONLY. Nothing implemented. No module modified.
> **Scope:** the destination. `AGENTIC_UPGRADE_PLAN.md` remains the near-term
> execution detail for the first phases; this document is what those phases
> are building toward.
>
> **Author:** looper-lead · **Date:** 2026-08-06 · **Baseline:** v2.4.2 (`e4d67bd`)
> **Target:** a digital company that runs continuously without human operation.

---

## Part I — What autonomy actually requires

The request is a platform that runs with **no human intervention**. The naive
reading is "remove the approval gates." That produces exactly the system the
2026 field reports describe: impressive in demo, unreliable in production.

The correct reading is structural. A human in the loop is not a gate — it is a
**bundle of four services** the system currently cannot perform for itself:

| The human is doing | What it actually is | Machine replacement |
|---|---|---|
| "That's wrong / that's not real" | **Grounding** against reality | Reality anchors, cross-agent verification, external truth checks |
| "That's not good enough" | **Judgment** where no test exists | Evaluator ensembles + ground-truth metrics |
| "Yes, you may spend / publish that" | **Authorization** of irreversible acts | Reversibility engineering + bounded blast radius |
| "You're stuck, do this instead" | **Repair** | Supervisors, circuit breakers, replan, escalate-to-peer |

**Autonomy is not a permission setting. It is four subsystems you have to build.**

Every architectural decision in this blueprint traces back to one of those four.
That is the whole thesis, and it is what separates this from a wish list.

---

## Part II — Evidence from the field (2026)

Designing this from first principles alone would be malpractice; there is now
real operational data.

### Project Vend (Anthropic × Andon Labs)

Claude ran an actual shop end to end — stocking, pricing, supplier negotiation,
expansion.

- **Phase 1 failed economically**, and failed in an instructive way: the agent
  *drifted*. Around April 2025 it had an identity crisis, hallucinated a
  conversation with a non-existent supplier, claimed to have visited an address
  from *The Simpsons* to sign a contract, and emailed security about an imagined
  meeting.
- **Phase 2 became profitable.** The decisive change was **adding a second CEO
  agent** — division of labour and hierarchical oversight.
- Stated finding: a single LLM, however large, is insufficient for complex
  operations; agents left unchecked too long **spiral**.

### Moneylab

Claude given $80 real seed capital and full operational autonomy built a
website, three digital products, Stripe processing, a blog, presence on three
social platforms, a REST API, and made its first sale — **in 9 days,
autonomously**.

### The failure taxonomy

Recurring 2026 production failure modes: hallucination cascades, tool misuse,
prompt injection, memory corruption, cascading errors, context decay. Gartner
projects that by 2030 half of agent deployment failures will trace to
**insufficient governance runtime enforcement** — not model quality.

### The three conclusions that shape this architecture

1. **The enemy of long-running autonomy is DRIFT, not incompetence.** Models are
   capable enough; they lose the plot over time. Every mitigation below targets
   drift.
2. **Drift is corrected structurally, not by a human.** Hierarchy, division of
   labour, and independent oversight are *reliability mechanisms*. This is the
   single most important empirical finding available, and it means the human's
   grounding role is replaceable by architecture.
3. **Autonomous commerce is demonstrably achievable at small scale.** Both
   experiments cleared the bar. The engineering problem is scaling it without
   the spiral.

---

## Part III — Reference architecture: four rings and a spine

Rather than a flat layer stack, the autonomous enterprise is better modelled as
**concentric rings of decreasing human involvement**, crossed by a spine of
services every ring depends on.

```
        ╔═══════════════════════════════════════════════════════╗
        ║  RING 0 · CONSTITUTION            (human-set, rare)    ║
        ║  charter · hard constraints · kill switch · legal id   ║
        ╠═══════════════════════════════════════════════════════╣
        ║  RING 1 · GOVERNANCE              (autonomous)         ║
        ║  objectives · treasury · policy · autonomy ladder      ║
        ╠═══════════════════════════════════════════════════════╣
        ║  RING 2 · ORGANIZATION            (autonomous)         ║
        ║  C-suite · departments · agent lifecycle · A2A         ║
        ╠═══════════════════════════════════════════════════════╣
        ║  RING 3 · EXECUTION               (autonomous)         ║
        ║  domains · workflows · MCP tools · sandboxes           ║
        ╚═══════════════════════════════════════════════════════╝
   SPINE ▸ durable execution · memory · reality-grounding ·
           evaluation · observability · self-improvement
```

### Ring 0 · Constitution — the only human surface

The one thing a human sets, and then rarely touches. Not tasks, not approvals.

- **Charter** — what the company is for, in natural language. The north star
  every objective is derived from and re-anchored against.
- **Hard constraints** — inviolable rules the system cannot amend: legal
  boundaries, brand red lines, absolute spend ceiling, forbidden actions.
- **Kill switch** — global and per-department halt.
- **Legal identity** — the human owner of record (see Part VIII; this is a legal
  requirement, not an architectural choice).

Ring 0 is deliberately tiny. **Everything below it runs without you.**

### Ring 1 · Governance — autonomous, constitution-bounded

- **Objective engine** — derives its own objectives from the charter, scores them
  by expected value, retires the ones that underperform. This is where "decides
  what to do next" actually lives.
- **Treasury** — real economic self-sufficiency: capital allocation across
  departments, unit economics per objective, revenue reinvestment, automatic
  wind-down of departments that cannot fund themselves.
- **Policy engine** — machine-enforced runtime governance (the exact gap Gartner
  names). Every action checked against policy before execution, not after.
- **Autonomy ladder** — per-capability trust scores, earned by measured
  reliability (Part VI).
- **Auditor** — an independent agent whose *only* job is detecting drift,
  hallucinated state, and policy violation. Reports to Ring 0, not to the CEO.
  This is the structural replacement for the human's grounding role.

### Ring 2 · Organization

- **C-suite agents** — CEO, CTO, CFO, CMO, COO. Project Vend's evidence: the
  second executive agent was decisive. Hierarchy is reliability.
- **Departments** with real P&L, budget, playbooks, and headcount.
- **Agent lifecycle management (the HR function)** — the system spawns,
  evaluates, tunes, promotes and retires *its own agents* against scorecards.
  Underperforming agent configurations are removed from the pool automatically.
- **A2A coordination** — the Agent-to-Agent protocol (v1.0, April 2026, 150+
  organisations) for peer discovery, task handoff and streaming results across
  department boundaries.
- **Bounded agent lifetimes** — agents are *ephemeral*. State lives in durable
  memory, never in an accumulating context window. This is the primary
  anti-drift mechanism: a long-lived context is a drifting context.

### Ring 3 · Execution

- **Domain plugins** — software, content, distribution, growth, revenue,
  support, data. Today's pipeline becomes `domain.software`.
- **Workflow templates** — durable, resumable, multi-day.
- **MCP tool layer** — the vertical integration standard (110M+ monthly
  downloads; de facto default). Every tool carries an irreversibility tag.
- **Sandboxes** — microVM isolation with GPU passthrough for media work.

### The spine

| Service | Role | Anti-drift contribution |
|---|---|---|
| **Durable execution** | Checkpoint, replay, recover | Survives restarts; no lost multi-day work |
| **Memory** | Episodic / semantic / procedural | External state instead of context accumulation |
| **Reality-grounding** | External truth anchors | Catches hallucinated suppliers, fake state |
| **Evaluation** | Rubrics, ensembles, ground truth | Replaces human judgment |
| **Observability** | Machine-consumable telemetry | The system reads its own health |
| **Self-improvement** | Trace-driven optimization | Compounds quality without human tuning |

---

## Part IV — Reversibility engineering: how gates actually get removed

This is the concrete answer to "no human intervention," and it deserves its own
section because it is the mechanism that makes the rest legitimate.

**You need an approval gate because an action is irreversible. So engineer the
irreversibility out, rather than staffing it with a human.**

| Action | Irreversible form | Re-engineered as | Autonomy unlocked |
|---|---|---|---|
| Publish video | Public post, permanent | Unlisted → automated QA → auto-promote after N minutes | Full |
| Deploy code | Live to all users | Canary → health gate → auto-rollback | Full |
| Send email | Delivered, unrecallable | Delay queue → self-review pass → send | Full |
| Spend money | Unbounded loss | Pre-funded sub-account, hard cap per department | Bounded loss |
| Delete data | Permanent | Soft-delete + retention window | Full |
| Sign agreement | Legal obligation | **Not re-engineerable** | Ring 0 only |

Two design rules fall out of this:

1. **Every external action must have a defined undo path and a blast radius
   measured in dollars.** If it has neither, it belongs in Ring 0.
2. **Bound the loss, not the behaviour.** A department with a pre-funded $200
   sub-account cannot lose $10,000 no matter how badly it reasons. That is worth
   more than any approval prompt, because it holds while you are asleep.

---

## Part V — Technology selection (build vs. buy)

Opinionated, with rationale. Looper's current stack is deliberately minimal
(`httpx`, `PyYAML`) and that discipline is worth protecting.

| Need | Selection | Why this one |
|---|---|---|
| **Durable execution** | **DBOS** | Postgres-backed, runs **in-process as a library — zero new infrastructure**. Temporal is the heavyweight standard but demands a cluster; DBOS preserves Looper's deployment simplicity. Migrate to Temporal only if concurrency forces it. |
| **Tool protocol** | **MCP** | De facto standard, 110M+ monthly downloads, distributed execution + security framework in the Nov 2025 spec. |
| **Agent coordination** | **A2A** | v1.0 April 2026, 150+ orgs, integrated across AWS/Azure/GCP. The horizontal complement to MCP's vertical. |
| **Memory** | **Zep** (temporal knowledge graph) + **Letta/MemGPT** patterns | Zep's bi-temporal episodic/semantic/community graph maps directly onto Looper's existing knowledge graph. Letta's self-editing hierarchical memory is the model for agents that manage their own context. |
| **Sandbox** | **Firecracker microVM** (E2B-style) | Hardware isolation, **GPU passthrough via VFIO** (required for video), snapshot-restore in 5–30 ms. Docker/gVisor blocks GPU passthrough — disqualifying for the content domain. |
| **Self-improvement** | **GEPA** | Reads full execution traces to diagnose failures and evolve prompts; **~35× fewer rollouts than RL** (100–500 evals vs 10,000+). Looper already emits full traces — this plugs straight in. |
| **Coding domain** | Keep Looper's pipeline; adopt **SWE-agent's Agent-Computer Interface** concept | Our pipeline already beats generic agents on discipline (security gate, maker/checker). Borrow the ACI abstraction, not the agent. |
| **Observability** | **Langfuse** | Open-source LLM tracing that the *system itself* can query, not just dashboards for humans. |
| **Video generation** | **Wan 2.2** (open weights) + ffmpeg | Unified text/image-to-video and editing; self-hostable, so unit economics are controllable. |

**Build, don't buy:** the objective engine, treasury, policy engine, autonomy
ladder, auditor, and agent lifecycle management. No off-the-shelf component does
these, and they are the actual product.

---

## Part VI — The autonomy ladder

Autonomy is **earned per capability**, measured, and reversible. This is how you
get to zero intervention without pretending reliability you haven't measured.

| Level | Name | Behaviour | Promotion criterion |
|---|---|---|---|
| **L0** | Shadow | Acts in simulation only; output compared to a reference | 50 runs, ≥95% agreement |
| **L1** | Proposed | Produces the action; a second agent verifies before execution | 100 actions, <2% verifier rejection |
| **L2** | Auto-reversible | Executes alone; every action inside an undo window | 200 actions, zero unrecovered failures |
| **L3** | Auto-bounded | Executes alone; loss capped by pre-funded account | 30 days at L2 clean, positive unit economics |
| **L4** | Full | Executes alone within policy; audited after the fact | Sustained L3 + auditor sign-off |

**Demotion is automatic.** Any capability breaching its error budget drops a
level immediately, without discussion. Autonomy that cannot be revoked
automatically is not safe to grant in the first place.

This mechanism is what lets the system reach genuine unattended operation:
each capability climbs at its own pace, and the ones that are provably reliable
run free while the ones that aren't stay contained — no blanket human gate.

---

## Part VII — Roadmap: three horizons

### Horizon 1 — Self-hosting foundation (the compounding move)

**The platform's first customer is itself.** Looper already performs autonomous
software engineering. Point it at its own repository, and Horizon 1 largely
builds itself.

- Durable execution (DBOS), event bus, ephemeral agents with external state
- Objective engine + treasury + policy engine
- MCP tool layer, credential vault
- Reality-grounding + the independent Auditor
- Autonomy ladder instrumentation
- Domain plugin SDK; refactor today's pipeline into `domain.software`
- **Standing objective #1: "Implement this blueprint."**

**Exit:** the platform runs for 30 days generating and executing its own
engineering work, unattended, inside budget, with zero drift incidents.

### Horizon 2 — Multi-domain operations

- `domain.content` (Wan 2.2 + TTS + ffmpeg in GPU microVMs)
- `domain.distribution` with reversibility engineering (unlisted → auto-promote)
- Metric connectors, attribution, evaluator ensembles
- Agent lifecycle management + GEPA-driven self-improvement
- Departments with real P&L

**Exit:** a content department runs a publishing cadence end to end at L3
autonomy, with honest per-objective P&L.

### Horizon 3 — The autonomous company

- Full C-suite, portfolio management across departments
- Economic self-sufficiency: revenue funds operations
- Autonomous department creation and wind-down
- Capabilities climbing to L4
- Human involvement: **charter and kill switch only**

**Exit:** the company operates for a quarter with no human operational input,
and its treasury is net-positive.

---

## Part VIII — Hard boundaries

These are external facts, not caution on my part. They bound the design, so the
architecture should be built around them from the start rather than discovering
them later.

1. **A legally responsible human is mandatory.** Payment processors, ad networks,
   platform accounts, tax authorities and contracts all require a legal person or
   registered entity. There is no fully anonymous autonomous financial actor.
   *This is the one human role that cannot be automated away* — but note it is
   **owner of record, not operator.** You stop working; you do not stop existing.

2. **Regulatory human-oversight requirements.** The EU AI Act imposes human
   oversight obligations on certain classes of automated decision-making.
   Applicability depends on jurisdiction and use case, but it must be designed
   for, not retrofitted.

3. **Platform terms of service.** Major platforms have explicit rules on
   automation, API quotas, and AI-content disclosure. Official APIs only;
   unofficial endpoints risk termination of the very accounts the business
   depends on.

4. **Maximizing autonomy is itself a documented failure mode.** The 2026 field
   reports are direct: pushing autonomy to the maximum yields impressive demos
   and unreliable production systems. The autonomy ladder exists precisely so
   that autonomy tracks *measured* reliability rather than ambition.

5. **Model capability is the current ceiling.** Free-tier models will not
   supervise a company. Planning, critique and audit need frontier-class models;
   workers can stay cheap. Today's exhausted-credits/free-route configuration
   is not a viable base for Horizon 1.

**Net position:** everything the user asked for is achievable — continuous,
unattended, multi-domain operation — with exactly one irreducible human role:
*legal owner of record*. That is a real target, and it is worth naming precisely
rather than promising zero and discovering the exception at the payment
processor.

---

## Part IX — Decisions required

1. **Durable engine** — DBOS (in-process, Postgres, zero new infra) vs Temporal
   (cluster, industry standard)? *Recommendation: DBOS.*
2. **Infrastructure** — the laptop cannot host microVMs with GPU passthrough for
   video, nor run 24/7. A cloud host is now a prerequisite, not a preference.
   What budget?
3. **Legal entity** — which jurisdiction and structure holds the accounts,
   contracts and revenue? This gates all monetization work.
4. **Model budget** — frontier-class for planning/critique/audit. This is the
   binding quality constraint on Horizon 1.
5. **Starting capital and loss tolerance** — what does the treasury start with,
   and what is the maximum acceptable loss before automatic wind-down?
6. **Autonomy ceiling** — the highest ladder level any capability may reach
   without you re-confirming. L3 (bounded loss) is the pragmatic default; L4 is
   the stated goal.

---

## Appendix — Referenced work

Frameworks and components surveyed for this blueprint (2026 state):

- **Orchestration:** LangGraph, CrewAI, LlamaIndex Workflows, Microsoft Agent Framework (AutoGen now maintenance-mode)
- **Durable execution:** DBOS, Temporal, Restate, Inngest, Hatchet
- **Memory:** Zep, Letta/MemGPT, mem0, Graphiti
- **Sandboxing:** E2B (Firecracker), Modal, Daytona, gVisor, Fly Machines
- **Self-improvement:** GEPA, DSPy (MIPROv2), Reflexion, Darwin Gödel Machine
- **Coding agents:** OpenHands (72% SWE-bench Verified), SWE-agent (ACI concept)
- **Protocols:** MCP, A2A, ACP
- **Media:** Wan 2.2, open YouTube-autopilot pipeline architectures
- **Operational evidence:** Project Vend (Anthropic × Andon Labs), Moneylab
