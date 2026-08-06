"""Typed domain objects shared across the platform.

Kept dependency-free so every layer (state, agents, loop, cli) can import them
without pulling in HTTP/config machinery.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

# Task lifecycle:
#   pending -> [checkout] -> planning -> working -> verifying -> securing
#   -> reviewing -> awaiting_approval (human gate) -> approved -> publishing
#   -> published
# `checkout` occurs only for repo-backed projects (clone + task branch).
# TERMINAL states end the loop for a task. PAUSED states wait on the user and
# must survive daemon restarts without being requeued.
#
# `needs_input` is a PAUSED (not terminal) state: per the no-dead-end rule, a
# leader that is stuck, missing requirements, or has a question parks the task
# here and notifies the user instead of failing. The user answers in the leader
# chat and the task resumes from where it left off.
TERMINAL_STATES = {"published", "failed", "blocked"}

def _task_can_cancel(status: str) -> bool:
    """Cancel if the task is not yet terminal and not waiting for approval."""
    return status not in TERMINAL_STATES and status != "awaiting_approval"
PAUSED_STATES = {"awaiting_approval", "approved", "needs_input"}

# Ordered pipeline stages, for the live task view's flow diagram. Each entry is
# (stage, which agent owns it, human label).
PIPELINE_STAGES: list[tuple[str, str, str]] = [
    ("pending", "queue", "Queued"),
    ("checkout", "repo", "Checkout"),
    ("planning", "leader", "Leader planning"),
    ("working", "worker", "Workers building"),
    ("verifying", "verify", "Verification gates"),
    ("securing", "security", "Security review"),
    ("reviewing", "leader", "Leader review"),
    ("awaiting_approval", "human", "Awaiting your approval"),
    ("approved", "human", "Approved"),
    ("publishing", "repo", "Publishing"),
    ("published", "done", "Published"),
]

STAGE_AGENT = {s: a for s, a, _l in PIPELINE_STAGES}
STAGE_LABEL = {s: l for s, _a, l in PIPELINE_STAGES}


class Milestone(str, Enum):
    """Notification milestones surfaced to the user (Plan 2, Section 12.4)."""

    TASK_COMPLETED = "task_completed"        # ✅ published
    READY_FOR_REVIEW = "ready_for_review"    # 👀 reached the review stage
    READY_TO_PUBLISH = "ready_to_publish"    # 🚀 passed all gates, publishing
    BUILD_FAILED = "build_failed"            # ❌ verification failed
    NEEDS_ATTENTION = "needs_attention"      # ⚠️ blocked / refusal / input needed


@dataclass
class Task:
    description: str
    project_id: str
    verify_commands: list[str] = field(default_factory=list)
    # Sequential, human-quotable id in the form `#1000XXXX`. Allocated by the
    # store (Store.add) from a monotonic counter so ids read like ticket
    # numbers instead of uuid hex. The placeholder below is only used for
    # in-memory Tasks that are never persisted; anything that reaches SQLite
    # gets a real sequential id.
    id: str = field(default_factory=lambda: f"#TMP{uuid.uuid4().hex[:6]}")
    status: str = "pending"
    attempts: int = 0
    result: str = ""
    activity: str = ""        # live "what the agent is doing right now" line
    stage: str = ""           # current pipeline stage (live view)
    agent: str = ""           # which agent owns the current stage
    thinking: str = ""        # latest model reasoning excerpt (live view)
    question: str = ""        # leader's question when status == needs_input
    loop: str = "linear"      # execution-loop strategy (see loopeng/loops.py)
    created_at: float = 0.0
    updated_at: float = 0.0

    @property
    def display_id(self) -> str:
        """`#1000XXXX` for humans. The stored id stays URL-safe (digits)."""
        return f"#{self.id}" if self.id.isdigit() else self.id

    @staticmethod
    def from_row(row: Any) -> "Task":
        keys = row.keys() if hasattr(row, "keys") else []
        has = lambda k: (k in keys) or (k in row)
        return Task(
            id=row["id"],
            description=row["description"],
            project_id=row["project_id"],
            verify_commands=json.loads(row["verify_commands"]),
            status=row["status"],
            attempts=row["attempts"],
            result=row["result"] if has("result") else "",
            activity=row["activity"] if has("activity") else "",
            stage=row["stage"] if has("stage") else "",
            agent=row["agent"] if has("agent") else "",
            thinking=row["thinking"] if has("thinking") else "",
            question=row["question"] if has("question") else "",
            loop=row["loop"] if has("loop") else "linear",
            created_at=row["created_at"] if has("created_at") else 0.0,
            updated_at=row["updated_at"] if has("updated_at") else 0.0,
        )


@dataclass
class Subtask:
    id: str
    title: str
    instructions: str


@dataclass
class Plan:
    subtasks: list[Subtask]
    notes: str = ""

    def to_json(self) -> str:
        return json.dumps({
            "subtasks": [{"id": s.id, "title": s.title,
                         "instructions": s.instructions}
                        for s in self.subtasks],
            "notes": self.notes,
        })

    @staticmethod
    def from_json(text: str) -> "Plan":
        data = json.loads(text)
        return Plan(
            subtasks=[Subtask(id=s["id"], title=s["title"],
                              instructions=s["instructions"])
                     for s in data.get("subtasks", [])],
            notes=data.get("notes", ""))


@dataclass
class Finding:
    severity: str  # critical | high | medium | low | info
    title: str
    detail: str
    file: str = ""
    source: str = ""  # semgrep | bandit | llm

    SEVERITY_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1, "info": 0}

    def rank(self) -> int:
        return self.SEVERITY_RANK.get(self.severity.lower(), 0)


@dataclass
class Review:
    verdict: str  # approve | revise
    feedback: str = ""


@dataclass
class StepResult:
    ok: bool
    output: str = ""


@dataclass
class RepoConfig:
    """Git repository a project works against (Milestone B).

    When present, tasks check the repository out, edit it in place, and publish
    by pushing a branch and opening a pull request instead of emitting files
    into an empty folder.
    """

    url: str
    base_branch: str = "main"
    branch_prefix: str = "looper/task-"
    # publish mode: "pull_request" (push + open PR) | "branch" (push only)
    publish: str = "pull_request"
    commit_author_name: str = "looper"
    commit_author_email: str = "looper@users.noreply.github.com"
    # env var holding the token; the value itself never appears in config
    token_env: str = "GITHUB_TOKEN"
    # Extra hosts the token may be sent to (e.g. a GitHub Enterprise domain).
    # github.com is always trusted; anything else must be listed here, so a
    # mistyped or hostile URL cannot exfiltrate the credential.
    allowed_credential_hosts: list[str] = field(default_factory=list)


@dataclass
class ProjectConfig:
    """One isolated project's workflow configuration (requirement 8)."""

    id: str
    name: str
    leader: str                 # model alias from litellm.yaml
    worker: str                 # model alias from litellm.yaml
    worker_concurrency: int = 3
    effort: str = "high"
    verify: list[str] = field(default_factory=list)
    require_approval: bool = True   # human confirmation before publish
    # Approval workflow (supersedes the require_approval bool when set):
    #   "required" — human gate before publish (the default, safest)
    #   "plan"     — human gate right after PLAN, then auto-publish once gates pass
    #   "auto"     — no human gate; publish automatically after all gates pass
    #   "bypass"   — no human gate AND skip the maker/checker review stage
    # Default is "" (unset), NOT a concrete mode — see __post_init__. A
    # non-empty default here would only let the require_approval bool fallback
    # apply to callers that happen to pass approval_mode="" explicitly (as the
    # YAML loader does), silently NOT applying it to any other construction
    # path (tests, the web console's project editor, future code). Resolving
    # in __post_init__ makes every construction path — YAML, tests, webapp —
    # behave identically.
    approval_mode: str = ""
    repository: "RepoConfig | None" = None   # None = greenfield generation

    def __post_init__(self) -> None:
        if not self.approval_mode:
            # Back-compat: derive from the legacy bool.
            self.approval_mode = "required" if self.require_approval else "auto"
        elif self.approval_mode not in APPROVAL_MODES:
            # Fail SAFE, not open: an unrecognized mode (typo in a hand-edited
            # YAML file, a bad value from the web console) must never silently
            # disable the human approval gate. Falling through as if it were
            # "auto" would do exactly that, so reject it loudly instead.
            raise ValueError(
                f"invalid approval_mode {self.approval_mode!r} for project "
                f"{self.id!r} — must be one of {APPROVAL_MODES}")
        # Keep the bool consistent for any legacy code that still reads it.
        self.require_approval = self.approval_mode in ("required", "plan")


APPROVAL_MODES = ("required", "plan", "auto", "bypass")
