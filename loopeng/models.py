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
TERMINAL_STATES = {"published", "failed", "blocked"}
PAUSED_STATES = {"awaiting_approval", "approved"}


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
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    status: str = "pending"
    attempts: int = 0
    result: str = ""

    @staticmethod
    def from_row(row: Any) -> "Task":
        return Task(
            id=row["id"],
            description=row["description"],
            project_id=row["project_id"],
            verify_commands=json.loads(row["verify_commands"]),
            status=row["status"],
            attempts=row["attempts"],
            result=row["result"],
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
    repository: "RepoConfig | None" = None   # None = greenfield generation
