# Looper → Autonomous Enterprise Platform — Architecture & Upgrade Plan

> **Status:** PLAN ONLY. Nothing in this document has been implemented. No
> existing module has been modified. This is the design record for turning
> Looper from an autonomous *coding* platform into an autonomous *business
> operations* platform.
>
> **Author:** looper-lead · **Date:** 2026-08-06 · **Baseline:** v2.4.2 (`e4d67bd`)

---

## 1. Executive summary

Looper today is an excellent **autonomous software task runner**. It is not yet
an **agentic organization**, and the difference is structural rather than
cosmetic.

The single sentence that captures the gap:

> **Looper executes instructions; an agentic platform pursues objectives.**

Everything in this plan follows from that. Today a human decides *what should
happen*, writes it as a task, and Looper reliably makes it happen. To run
business operations, the platform must decide what should happen next, act on
the outside world, observe the consequences, and adjust — continuously, across
many domains at once, inside budget and policy limits.

The upgrade is not "add a video feature." It is four structural changes:

1. **Introduce `Objective` above `Task`** — a durable goal with an owner, a
   budget, success metrics, and a policy scope, which continuously generates
   its own stream of work.
2. **Make the pipeline domain-pluggable** — the current code pipeline becomes
   *one* plugin (`domain.software`) rather than the whole platform, so content,
   distribution, growth, and revenue can be added as peers.
3. **Give agents an external action surface** — MCP tools, a credential vault,
   browser automation, and publishing adapters, so work can leave the repo.
4. **Close the outcome loop** — ingest real-world metrics after publish, attribute
   them back to the objective, and refine the playbooks that generated the work.

Plus one enabling change that everything else depends on: **durable,
event-driven execution**, because a content campaign or a deploy-and-operate
cycle runs for days or weeks and cannot live in an in-memory asyncio loop.

---

## 2. Where we actually are (baseline v2.4.2)

Verified by reading the code, not from memory.

| Dimension | Current implementation | Location |
|---|---|---|
| Unit of work | `Task` — description + project_id, single-shot | `loopeng/models.py` |
| Pipeline | 9 fixed stages, linear | `loopeng/loop.py` |
| Agent roles | Leader, Worker, Security (3) | `loopeng/agents/` |
| Orchestrator | CEO agent, ~20 tools over the platform itself | `webapp/ceo.py` |
| Work origin | `QueueSource` (human) + `GitHubIssuesSource` | `loopeng/discover.py` |
| Action surface | write file · run shell · git commit/push/PR | `loopeng/harness/`, `loopeng/repo.py` |
| Verification | shell commands (deterministic tests only) | `loopeng/harness/verify.py` |
| Execution engine | in-memory asyncio heartbeat, 15 s, max 10 tasks | `loopeng/daemon.py` |
| Memory | per-project notes + knowledge graph + membackbone | `loopeng/memory.py`, `knowledge.py` |
| Terminal state | `published` | `loopeng/loop.py` |
| Execution strategies | 5 loops (linear + 4 experimental) | `loopeng/loops.py` |

**What is genuinely strong and must be preserved:**

- The maker/checker discipline (leader plans, worker builds, independent review)
- The security gate and the human approval gate
- Provider-agnostic model access through the LiteLLM gateway
- Full observability/tracing and the live console
- The verification-before-"done" principle — this is the platform's core value
  and it must be extended to new domains, never diluted

---

## 3. Diagnosis — the six structural gaps

### G1 · No intent hierarchy

The atom is a `Task`. There is no `Objective` ("grow the channel to 10k subs by
Q4, budget $300/mo") that persists, decomposes itself into a stream of tasks
over weeks, and is measured against a real-world outcome. Agentic behaviour
begins at the goal, not the instruction.

### G2 · Work is human-triggered, never self-generated

`QueueSource` waits for a human; `GitHubIssuesSource` waits for a filed issue.
The plan record explicitly notes autonomous task generation is switched off by
design ("seam only, avoids runaway"). That was correct for a coding tool — it is
the defining limitation for an autonomous business.

### G3 · Single hardcoded domain

Every stage of `loop.py` assumes the deliverable is source code in a workspace:
`_apply()` writes files, `_verify_loop()` runs shell test commands,
`_publish_to_repo()` does git. A video, a campaign, an invoice, a support reply
cannot travel this pipeline. The domain must become a plugin.

### G4 · Actions stop at the repo boundary

The complete action surface is: write a file, run a shell command, push to git.
There is no way to call the YouTube API, drive a browser, send an email, read an
analytics dashboard, or move money. Without an external action surface there are
no "business operations" — only code generation.

### G5 · No outcome loop (the missing half)

The terminal state is `published`. Nothing observes what happened next: did the
video get watched, did the feature reduce churn, did revenue arrive. Without
outcome ingestion, "continuously improve the workflow" is structurally
impossible — the system has no signal to improve against.

### G6 · Non-durable, non-scheduled execution

The engine is an in-memory asyncio loop; the handoff notes confirm state is lost
on every console restart. There is no cron, no webhook intake, no event
triggers, no workflow checkpointing. Multi-day campaigns and deploy-and-operate
cycles cannot run on this foundation.

### Supporting gaps

- No budget or cost governance (critical *before* autonomous generation is enabled)
- No org/role model beyond 3 roles; no delegated authority
- No policy engine (what may an agent do unattended?)
- No evaluation method for non-deterministic output (you cannot unit-test a video)
- No credential vault; no sandbox isolation beyond a directory
- No agent-to-agent messaging or shared working memory per objective

---

## 4. Target architecture — eight layers

```
┌─────────────────────────────────────────────────────────────────┐
│ L8  OBSERVABILITY & CONTROL   P&L · scorecards · kill switch     │
├─────────────────────────────────────────────────────────────────┤
│ L7  FEEDBACK & LEARNING       metrics · attribution · playbooks  │
├─────────────────────────────────────────────────────────────────┤
│ L6  MEMORY & KNOWLEDGE        episodic · semantic · procedural   │
├─────────────────────────────────────────────────────────────────┤
│ L5  EXECUTION & SANDBOX       containers · GPU · egress control  │
├─────────────────────────────────────────────────────────────────┤
│ L4  TOOLS & INTEGRATIONS      MCP registry · vault · browser     │
├─────────────────────────────────────────────────────────────────┤
│ L3  CAPABILITY / DOMAIN       software · content · distribution  │
│     PLUGINS                   growth · revenue · support · data  │
├─────────────────────────────────────────────────────────────────┤
│ L2  ORCHESTRATION             CEO → heads → leads → workers      │
│                               durable workflows · messaging      │
├─────────────────────────────────────────────────────────────────┤
│ L1  INTENT & GOVERNANCE       objectives · budgets · policy      │
└─────────────────────────────────────────────────────────────────┘
```

### L1 · Intent & Governance *(new)*

The layer that makes the system agentic.

- **`Objective`** — durable goal: owner department, success metrics, budget,
  time horizon, policy scope, status, parent/child links. Objectives *generate*
  tasks; they are never "completed" by a single task.
- **`KeyResult`** — measurable target bound to a real metric source.
- **`Policy`** — machine-enforced rules: spend ceilings, irreversibility tiers,
  brand/legal constraints, required approvals, escalation triggers.
- **`Budget`** — enforced, not advisory: model spend, API spend, ad spend,
  compute. Enforcement lands *before* autonomous generation is enabled.

### L2 · Orchestration *(upgrade)*

- **Durable workflow engine** — checkpointed, resumable, retryable, with
  compensation steps for partially-completed real-world actions. Survives restart.
- **Event bus** — everything becomes an event: `objective.created`,
  `task.completed`, `metric.received`, `webhook.youtube.comment`, `alert.fired`.
- **Agent hierarchy** — CEO → Department Heads → Team Leads → Workers → Critics.
- **Agent-to-agent messaging** + a per-objective shared blackboard so agents
  collaborate rather than each re-deriving context.
- **Escalation routing** — a clear, typed path from agent uncertainty to human
  decision.

### L3 · Capability / Domain Plugins *(new — the key seam)*

A domain plugin registers a bundle:

```python
class DomainPlugin(Protocol):
    id: str                           # "software" | "content" | ...
    roles: list[AgentRole]            # domain-specific agents
    tools: list[ToolSpec]             # MCP tools this domain may use
    workflows: list[WorkflowTemplate] # reusable multi-step procedures
    artifacts: list[ArtifactType]     # what it produces (code, video, post…)
    evaluators: list[Evaluator]       # how "good" is judged in this domain
    publishers: list[PublishAdapter]  # how output reaches the world
```

Planned domains: `software` *(refactor of today's pipeline)*, `content`,
`distribution`, `growth`, `revenue`, `support`, `data`.

**The existing pipeline becomes `domain.software` — one plugin among peers, not
the platform itself.** This refactor is the highest-leverage single change in
the plan.

### L4 · Tools & Integrations *(new)*

- **MCP as the tool standard.** Every integration is an MCP server. This gives a
  uniform contract, per-role capability scoping, and access to an existing
  ecosystem instead of bespoke adapters.
- **Tool registry** with per-role permissions and irreversibility tags.
- **Credential vault** — scoped, short-lived tokens; raw secrets never enter
  model context. Per-agent, per-domain scoping.
- **Browser automation** (Playwright) for surfaces with no API.
- **Media pipeline** — ffmpeg, TTS, image/video generation, GPU pool.

### L5 · Execution & Sandbox *(upgrade)*

- Containerized per-task sandboxes (today: a directory).
- Resource classes: `cpu-light`, `cpu-heavy`, `gpu`, `browser`,
  `network-restricted`.
- Per-domain egress allowlists — a content agent has no reason to reach a git
  remote.

### L6 · Memory & Knowledge *(upgrade existing)*

- **Episodic** — what happened: traces, decisions, outcomes.
- **Semantic** — what we know: the existing knowledge graph, extended.
- **Procedural** — **playbooks**: how we do things. *This is where learning lands.*
- **Org memory** — brand guidelines, tone, legal constraints, prior decisions.
- Hybrid vector + graph retrieval.

### L7 · Feedback & Learning *(new — closes the loop)*

- **Metric connectors** — YouTube Analytics, IG Insights, Stripe, GA4, Sentry,
  product telemetry.
- **Attribution** — objective → tasks → artifacts → metrics → revenue.
- **Evaluator agents** — rubric-based scoring where tests don't apply.
- **Playbook refinement** — outcomes update procedural memory.
- **Experiment framework** — A/B tests and bandits over titles, thumbnails,
  pricing, copy.

### L8 · Observability & Control *(upgrade)*

- Per-objective **P&L**: cost in, revenue out.
- Agent scorecards: success rate, cost per outcome, escalation rate.
- Live org view across departments.
- **Kill switch**, pause-department, spend alarms.
- Compliance-grade audit log for every external action.

---

## 5. The organizational model

Autonomy becomes tunable rather than binary when authority is explicit.

| Role | Responsibility | Authority |
|---|---|---|
| **Owner (human)** | Sets objectives, approves budget | Everything; holds kill switch |
| **CEO Agent** | Objectives → department mandates, budget allocation, cross-dept conflict | Within board-approved budget & policy |
| **Department Head** | Owns objectives, team, playbooks, dept budget | Scoped spend + reversible actions |
| **Team Lead** | Plans work *(today's Leader role, per domain)* | Task creation within objective |
| **Worker** | Executes | Sandbox only; no external writes |
| **Critic / Evaluator** | Independent quality gate per domain | Blocks promotion |
| **Security Officer** | Code/infra risk *(exists)* | Blocks publish |
| **Finance Controller** | Budget enforcement, P&L | Halts overspend |
| **Brand / Compliance Guardian** | Tone, claims, licensing, platform policy | Blocks external publish |
| **SRE / Monitor** | Health, incidents, rollback | Triggers incident workflows |

Every role carries three explicit limits: **capability scope** (which tools),
**spend limit**, and **irreversibility tier** it may act on unattended. This is
what allows autonomy to be dialled up safely, per department, over time.

---

## 6. End-to-end walkthroughs

### A · Content → publish → revenue

**Objective:** "Grow the YouTube channel to 10k subs and $2k/mo. Budget $300/mo."

1. **Content Head** decomposes into a recurring weekly cadence from a playbook
   and creates a durable scheduled workflow.
2. **Research agent** — trend/keyword analysis via APIs + browser; produces a
   topic backlog scored by opportunity.
3. **Scriptwriter agent** → **Critic** (brand rubric, factual check) → revision
   loop.
4. **Media workers** in a GPU sandbox: TTS voice, b-roll/image generation,
   ffmpeg assembly, thumbnail variants.
5. **Brand/Compliance Guardian** — music licensing, claim substantiation,
   platform policy, AI-disclosure requirements.
6. **Human approval gate** — mandatory at first; relaxable per policy once
   measured reliability justifies it.
7. **Distribution agent** — publishes via official YouTube Data API and Instagram
   Graph API; schedules; writes metadata.
8. **Metric connector** — ingests views, watch time, CTR, RPM at 24 h / 7 d / 30 d.
9. **Analyst** — attributes performance; updates topic scoring and the
   title/thumbnail playbook.
10. **Revenue agent** — tracks AdSense/affiliate/sponsor income into objective P&L.
11. Next cycle's plan is generated from what actually worked — **the loop closes.**

### B · Software — full lifecycle

**Objective:** "Ship and operate product X; keep p95 < 300 ms; close bugs in 48 h."

1. **Engineering Head** splits into three standing streams: feature, maintenance,
   incident.
2. **Feature** — today's pipeline runs unchanged as `domain.software`
   (plan → build → verify → secure → review → approve → PR).
3. **Deploy** — new stage: CI/CD adapter, canary, health check, automatic
   rollback.
4. **Operate** — monitoring connector (Sentry/Prometheus); an alert becomes an
   event that *spawns an incident workflow with no human trigger*.
5. **Bug** — error signature → reproduction task → fix → test → deploy. Closed
   loop.
6. **Maintenance** — scheduled dependency updates, security patches, tech-debt
   burndown from a standing objective.
7. **Feedback** — did the shipped feature move the product metric? Feeds the
   roadmap.

The point of walkthrough B: **almost none of today's code is thrown away.** It
becomes the highest-quality plugin in a larger system.

---

## 7. Tools & integrations required

| Category | Integrations | Auth model |
|---|---|---|
| **Content creation** | TTS, image/video gen, ffmpeg, stock media, GPU pool | API keys in vault |
| **Distribution** | YouTube Data API, Instagram Graph API, TikTok, X, LinkedIn | OAuth per channel |
| **Analytics** | YouTube Analytics, IG Insights, GA4, product telemetry | OAuth / service acct |
| **Revenue** | Stripe, AdSense, affiliate networks, invoicing | Scoped read-first keys |
| **Software** | GitHub *(exists)*, CI/CD, Sentry, Prometheus, cloud deploy | PAT / OIDC |
| **Comms** | Email, Slack/Telegram *(notify exists)*, support inbox | OAuth |
| **Generic** | Playwright browser, HTTP fetch, filesystem, shell *(exists)* | Sandbox-scoped |

**Standard:** every one of these is exposed as an **MCP server**, registered in
the tool registry with an irreversibility tag, and granted per-role.

---

## 8. Build phases

Sequenced by leverage and dependency, not by excitement. Each phase has an exit
criterion; no phase starts before its predecessor's exit criterion is met.

### Phase 0 — Structural foundations *(no new domains, nothing user-visible)*

**Goal:** make everything after this possible.

- Durable workflow engine + checkpointing
- Event bus; convert the heartbeat to event-driven
- `Objective` / `KeyResult` / `Policy` / `Budget` data models
- Domain plugin SDK (the L3 seam)
- **Refactor the existing pipeline into `domain.software` behind the seam**

**Exit:** all 12 suites + Cypress still green; existing behaviour byte-identical
from the user's perspective; engine survives restart mid-task.

### Phase 1 — Close the loop on the domain we already have

**Goal:** make software delivery genuinely agentic before adding breadth.

- Autonomous work generation: objective → task stream
- Budget enforcement + policy engine **(must land before generation is enabled)**
- MCP tool layer + credential vault
- Outcome tracking for software (deploy → monitor → incident → fix)

**Exit:** a standing objective produces, executes, and measures its own work for
7 days with zero human task submission and zero budget breach.

### Phase 2 — Prove the seam with a second domain

**Goal:** validate that the plugin architecture is real.

- `domain.content`: research → script → critic → media assembly
- Rubric-based evaluators for non-deterministic output
- GPU sandbox class
- **Stops at a draft artifact — no external publishing yet, deliberately**

**Exit:** a video is produced end-to-end and passes brand rubric, reviewed by a
human.

### Phase 3 — External action surface

**Goal:** first controlled contact with the outside world.

- Publishing adapters (YouTube, Instagram) via official APIs only
- Browser automation, sandbox hardening, egress allowlists
- Brand/Compliance Guardian gate
- Mandatory human approval on every external publish

**Exit:** 20 consecutive publishes with zero policy violations and a complete
audit trail.

### Phase 4 — Measurement & money

**Goal:** the outcome loop becomes real.

- Metric connectors + attribution model
- Per-objective P&L; revenue tracking
- Experiment framework (A/B, bandits)
- Playbook refinement from outcomes

**Exit:** the platform demonstrably changes its own next-cycle plan based on
measured results, and reports honest cost-vs-revenue per objective.

### Phase 5 — Organization scale

**Goal:** many departments, many objectives, minimal intervention.

- Department heads, portfolio management, budget allocation across objectives
- Agent scorecards; self-improving playbooks
- Progressive autonomy relaxation driven by measured reliability

**Exit:** multiple departments run concurrent objectives within budget, with
human involvement limited to objective-setting and exception handling.

---

## 9. Risks and hard constraints — read before committing

These are real and they shape the design. None of them is a reason not to build;
all of them are reasons to build in this order.

1. **Long-horizon reliability is the binding constraint.** Error compounds across
   autonomous steps; even strong models degrade over long unsupervised chains.
   *Mitigation:* short verified hops, durable checkpoints, independent critics,
   cheap rollback. Do not design for 200-step unsupervised autonomy.

2. **Irreversibility is the core danger.** A bad commit can be reverted. A video
   posted to a brand channel, an email to a customer, or spent ad budget cannot.
   *Recommendation:* permanent human gates on publishing to owned public
   channels, money movement, and customer communication — relaxed only per
   measured reliability, always under per-action spend caps.

3. **Platform terms of service are a genuine constraint.** YouTube, Instagram and
   TikTok have explicit rules on automation, API quotas, and increasingly on
   AI-generated content disclosure. Automating through unofficial endpoints
   risks account termination. *Use official APIs only; expect quota ceilings;
   implement disclosure where required.* This bounds the "auto-publish
   everywhere" ambition and should be designed around from day one.

4. **Be realistic about autonomous revenue.** Automated content monetization is a
   crowded, low-margin space with platform-dependent payouts and eligibility
   thresholds. The honest framing: the platform's job is to make revenue
   *experiments cheap and measurable*, not to guarantee income. Treat projected
   revenue as a hypothesis the system tests, and judge the platform on
   experiment throughput and measurement quality.

5. **Cost runaway.** Agents that generate their own work can burn budget fast.
   Budget enforcement is sequenced into Phase 1 *before* autonomous generation is
   switched on. This ordering is non-negotiable.

6. **Model capability vs. current setup.** The handoff record notes OpenRouter
   credits are exhausted and `:free` routes carry the workload. Free-tier models
   will not reliably plan and supervise a multi-department organization.
   Long-horizon planning and critique need frontier-class models; workers can
   stay cheap. This is a budget decision that gates Phase 1 quality.

7. **Compounding quality debt.** Bad playbooks reinforce themselves once learning
   is enabled. *Mitigation:* evaluator independence from the generator, plus
   scheduled human audit of playbook changes.

8. **Security surface growth.** Every integration is a new credential and a new
   egress path. Vault, per-role scoping, and egress allowlists are prerequisites
   for Phase 3, not later hardening.

---

## 10. Decisions needed from you

These change the design materially, so they are worth settling before Phase 0.

1. **Durable engine:** Temporal (industry-standard, heavier infra) vs. a
   SQLite-backed saga runner (light, fits the current zero-dependency stack)?
   *My recommendation:* start home-grown to preserve the current deployment
   simplicity; migrate to Temporal only if concurrency demands it.
2. **Infrastructure:** stay laptop-local, or move to a cloud VM now? Multi-day
   workflows and GPU video rendering both push toward cloud. This also revisits
   the deferred Phase 1 GCP decision in the main plan.
3. **Second domain:** content/video as you described, or a faster-feedback domain
   first to validate the outcome loop more cheaply?
4. **Autonomy ceiling:** what is the maximum irreversible action an agent may take
   unattended — in dollars, and in public visibility?
5. **Model budget:** are you willing to fund frontier-class models for planning
   and critique? This is the main quality lever for long-horizon autonomy.

---

## 11. What this plan deliberately does not do

- It does not modify any existing module. Phase 0 is a refactor *behind* a seam,
  preserving current behaviour exactly.
- It does not discard the existing pipeline. That pipeline is the platform's
  proven core and becomes its best plugin.
- It does not promise autonomous revenue. It promises a system that can run
  revenue experiments cheaply and measure them honestly.
- It does not enable autonomous external action before budget enforcement,
  policy, and audit are in place.
