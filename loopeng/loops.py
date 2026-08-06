"""Execution-loop registry — the top-5 orchestration strategies + the legacy loop.

This is the extensible selector for HOW a single task is run. The platform's
DEFAULT is the legacy linear loop (PLAN -> BUILD -> VERIFY -> SECURE -> REVIEW
-> HUMAN APPROVAL -> PUBLISH). This module names the other PROVEN orchestration
approaches the user may pick from the New Task dropdown, and declares the
contract each one must satisfy.

DESIGN PRINCIPLE: a "loop" is a *strategy object* that drives a task from its
brief to a publishable artifact. Each entry here is selected at task-submit
time and stored on the Task (`Task.loop`). The runner (`loopeng/loop.py`)
dispatches on that field. Crucially, the current pipeline stages
(PLAN/BUILD/VERIFY/SECURE/REVIEW/APPROVAL/PUBLISH) and the human approval gate
are RESPECTED BY EVERY loop — a strategy changes the *orchestration*, never
the safety contract.

WHY THESE FIVE (2026-08-06, informed by current OSS agent-orchestration
research):
  1. linear        — the legacy loop (unchanged, default). Simple, auditable,
                     maximally legible. Best when predictability > speed.
  2. plan_review   — "plan-then-review": leader produces a plan AND a
                     self-critique + improvement pass before dispatching
                     (MetaGPT-style "role separation", reviewer as a check).
                     Catches design errors before they cost build tokens.
  3. swarm         — concurrent workers on independent subtasks, then a single
                     integration/verify pass (OpenAI Agents/Swarm-style
                     parallel fan-out). Fast when subtasks are orthogonal.
  4. supervisor    — a supervisor (leader) loops over worker attempts, grading
                     + giving targeted feedback until gates pass (LangGraph
                     "supervisor" / reflection pattern). Quality-first for
                     hard or vague tasks.
  5. progressive   — "all-hands / iterative refinement": build a minimal
                     version, verify, then progressively add features in
                     successive rounds (MetaGPT 'code review' + rolling
                     construction). Good for large brownfield-style builds.

Every loop is EXPERIMENT-GRADED: unknown/experimental loops are accepted but
flagged. The legacy `linear` loop is ALWAYS available and is the default.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# Loop catalogue (id -> spec). This is THE single list; the UI dropdown and the
# runner both read it, so they can never drift.
# ---------------------------------------------------------------------------

_DEFAULT = "linear"


@dataclass(frozen=True)
class Loop:
    id: str
    label: str
    summary: str
    legacy: bool = False          # the pre-existing linear loop
    experimental: bool = False    # accepted but not yet battle-tested


LOOPS: list[Loop] = [
    Loop(
        "linear",
        "Linear pipeline (legacy, default)",
        "PLAN → BUILD → VERIFY → SECURE → REVIEW → APPROVAL → PUBLISH. Simple, "
        "auditable, sequential. Best for predictable tasks.",
        legacy=True,
    ),
    Loop(
        "plan_review",
        "Plan-then-review",
        "Leader plans, then self-reviews + improves the plan (role-separated "
        "reviewer) before any code is built. Catches design errors early, "
        "saves build tokens on wrong-headed work.",
        experimental=True,
    ),
    Loop(
        "swarm",
        "Swarm (parallel workers)",
        "Leader splits into independent subtasks; workers build them "
        "concurrently in parallel; one integration + verify pass at the end. "
        "Fastest when subtasks are orthogonal.",
        experimental=True,
    ),
    Loop(
        "supervisor",
        "Supervisor reflections",
        "A supervisor grades each worker attempt and feeds targeted feedback, "
        "looping until the verify gates pass. Quality-first for hard or vague "
        "tasks.",
        experimental=True,
    ),
    Loop(
        "progressive",
        "Progressive refinement",
        "Build a minimal working version, verify, then add features in "
        "successive rounds. Best for large brownfield-style builds.",
        experimental=True,
    ),
]

_LOOP_MAP: dict[str, Loop] = {l.id: l for l in LOOPS}


def all_loops() -> list[dict]:
    """Full catalogue for the UI dropdown (safe, no internals)."""
    return [{"id": l.id, "label": l.label, "summary": l.summary,
             "legacy": l.legacy, "experimental": l.experimental}
            for l in LOOPS]


def default_loop() -> str:
    return _DEFAULT


def is_valid(loop_id: str | None) -> bool:
    """True for the default, any known loop, or a future/experimental id."""
    if not loop_id or loop_id == _DEFAULT:
        return True
    return loop_id in _LOOP_MAP  # unknown ids are still accepted but flagged


def normalize(loop_id: str | None) -> str:
    """Return the canonical id to persist on a task (default if blank/unknown)."""
    if not loop_id or loop_id == _DEFAULT:
        return _DEFAULT
    return loop_id if loop_id in _LOOP_MAP else _DEFAULT


def describe(loop_id: str) -> dict:
    l = _LOOP_MAP.get(loop_id or _DEFAULT)
    if l is None:
        return {"id": loop_id or _DEFAULT, "label": loop_id or _DEFAULT,
                "summary": "", "legacy": False, "experimental": True}
    return {"id": l.id, "label": l.label, "summary": l.summary,
            "legacy": l.legacy, "experimental": l.experimental}
