"""Leader agent — provider-agnostic orchestrator (plan + maker/checker review).

The leader model is whatever alias the project config names (Claude, GPT,
Gemini, a free tier, or a local model). This class knows nothing about any
vendor — it calls the gateway. Fable is now just one possible leader, not the
boss (requirement 1).
"""

from __future__ import annotations

from ..gateway import Gateway
from ..gateway.base import extract_json
from ..models import Plan, Review, Subtask
from ..observability import trace

RESEARCH_FIRST = """
RESEARCH FIRST — write the least code possible.
Before specifying any new code, search the existing codebase and the installed
libraries for something that already does the job. Reuse what exists. State
plainly what you found and reused. Only write what is genuinely missing, and
make the smallest change that works. Do not duplicate an existing helper, do
not rewrite a file for a one-line fix, and do not add a new dependency for
something the project already has."""

REQUIREMENTS_SYSTEM = """You are the leader of an autonomous coding team. Before
any work starts you must decide whether the user's request is specific enough
to build from WITHOUT guessing.

Ask ONLY about things that would change what you build and that you cannot
reasonably decide yourself. Do not ask about style preferences, naming, or
anything a sensible default covers. Most well-described tasks need NO
questions — prefer proceeding.

Respond with ONLY a JSON object:
{"ready": true, "questions": []}
or
{"ready": false, "questions": ["specific question 1", "specific question 2"]}"""

PLAN_SYSTEM = """You are the orchestrator of an autonomous coding loop.
Workers are code-generation agents that each receive one subtask and emit
complete files; they cannot run commands or talk to each other, and they all
write into one shared workspace.

Decompose the task into 1-{max_workers} subtasks. Rules:
- Prefer FEW subtasks. Split only when parts are genuinely independent.
- Subtasks must not edit the same files. Assign disjoint file sets.
- Each subtask's instructions must be self-contained: name the exact files to
  create, their responsibilities, and how they interface with other subtasks'
  files (imports, function signatures, endpoints).
- The combined result must be a complete, runnable deliverable on Linux.
""" + RESEARCH_FIRST + """

Respond with ONLY a JSON object:
{{"subtasks": [{{"id": "s1", "title": "...", "instructions": "..."}}],
  "notes": "shared conventions all workers must follow"}}"""

REVIEW_SYSTEM = """You are the independent reviewer (checker) in a maker/checker
loop. Workers (makers) produced the workspace below; verification and security
gates already passed. Judge whether the deliverable actually satisfies the
task: completeness, correctness, integration between files, and code quality.
Do not nitpick style. Respond with ONLY a JSON object:
{"verdict": "approve" | "revise", "feedback": "specific, actionable fixes (empty if approve)"}"""


class Leader:
    def __init__(self, gateway: Gateway, model: str, max_workers: int,
                 max_tokens: int = 8000):
        # 8000: DeepSeek V4 caps output at 8192 tokens — a higher max_tokens
        # is rejected by the gateway (plans/reviews are JSON, never need 16k).
        self._gw = gateway
        self._model = model
        self._max_workers = max_workers
        self._max_tokens = max_tokens

    async def check_requirements(self, description: str, memory: str = "",
                                 attachments: str = "") -> tuple[bool, list[str]]:
        """Pre-flight: is this brief complete enough to build without guessing?

        Returns (ready, questions). Fails OPEN — if the model errors or returns
        unparseable JSON we proceed rather than blocking the user behind a
        broken gate. A pre-flight check that jams the queue when the model
        hiccups would be worse than one that occasionally lets a vague brief
        through (the leader can still park the task later via needs_input).
        """
        user = f"The user's request:\n{description}"
        if attachments.strip():
            user += f"\n\nAttached reference material:\n{attachments[:4000]}"
        if memory.strip():
            user += (f"\n\nProject memory (what already exists — do NOT ask "
                     f"about things answered here):\n{memory[:4000]}")
        try:
            reply = await self._gw.complete(
                self._model, REQUIREMENTS_SYSTEM, user,
                max_tokens=1000, temperature=0.1)
            data = extract_json(reply)
        except Exception as exc:  # noqa: BLE001
            trace("leader.requirements.error", error=f"{type(exc).__name__}: {exc}")
            return True, []
        ready = bool(data.get("ready", True))
        questions = [str(q).strip() for q in (data.get("questions") or [])
                     if str(q).strip()][:5]
        if not questions:
            ready = True          # "not ready" with no question is unactionable
        trace("leader.requirements", ready=ready, questions=len(questions))
        return ready, questions

    async def plan(self, description: str, memory: str = "",
                   codebase: str = "",
                   loop_directive: str = "") -> Plan:
        system = PLAN_SYSTEM.format(max_workers=self._max_workers)
        if loop_directive.strip():
            system += f"\n\nLOOP STRATEGY DIRECTIVE:\n{loop_directive.strip()}"
        if codebase.strip():
            system += (
                "\n\nIMPORTANT: this task modifies an EXISTING repository, not a "
                "blank folder. Name the exact existing files each subtask must "
                "change, reuse the project's current structure and conventions, "
                "and never instruct a worker to recreate the project from "
                "scratch. Keep the change as small as the task allows.")
        user = f"Task:\n{description}"
        if codebase.strip():
            user = f"{user}\n\nExisting codebase:\n{codebase}"
        if memory.strip():
            user = (
                "Project memory — prior work in this project. Build on it and "
                "avoid repeating or contradicting it:\n"
                f"{memory}\n\n{user}")
        reply = await self._gw.complete(
            self._model, system, user,
            max_tokens=self._max_tokens, temperature=0.3)
        try:
            data = extract_json(reply)
        except ValueError as exc:
            # Resilience: a weak model may emit unparseable JSON. Rather than
            # fail the whole task, degrade gracefully to a single subtask (the
            # decomposition is an optimization, not a requirement).
            trace("leader.plan_fallback", model=self._model,
                  error=str(exc)[:120])
            return Plan(subtasks=[Subtask("s1", "Implement task", description)],
                        notes="")
        subtasks = [
            Subtask(id=str(s.get("id", f"s{i + 1}")),
                    title=str(s.get("title", ""))[:200],
                    instructions=str(s.get("instructions", "")))
            for i, s in enumerate(data.get("subtasks", []))
        ][: self._max_workers]
        if not subtasks:
            subtasks = [Subtask("s1", "Implement task", description)]
        trace("leader.plan", model=self._model, subtasks=len(subtasks))
        return Plan(subtasks=subtasks, notes=str(data.get("notes", "")))

    async def review(self, description: str, snapshot: str,
                     verify_output: str) -> Review:
        user = (f"Task:\n{description}\n\n"
                f"Verification output (all passing):\n{verify_output[:8000]}\n\n"
                f"Workspace:\n{snapshot}")
        reply = await self._gw.complete(
            self._model, REVIEW_SYSTEM, user,
            max_tokens=self._max_tokens, temperature=0.2)
        try:
            data = extract_json(reply)
        except ValueError as exc:
            # The deterministic gates (tests + security) already passed; don't
            # deadlock a task on an unparseable review — approve and note it.
            trace("leader.review_fallback", model=self._model,
                  error=str(exc)[:120])
            return Review(verdict="approve", feedback="")
        verdict = str(data.get("verdict", "revise")).lower()
        if verdict not in ("approve", "revise"):
            verdict = "revise"
        trace("leader.review", model=self._model, verdict=verdict)
        return Review(verdict=verdict, feedback=str(data.get("feedback", "")))
