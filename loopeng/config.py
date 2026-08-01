"""Configuration loader — YAML files with ${ENV:-default} expansion.

Centralizes ALL platform and project settings so behavior is changed through
configuration, not code (requirements 1, 2, 8). Nothing here is guessed at
runtime; every value is resolved from config/ or the environment.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .models import ProjectConfig, RepoConfig

# Repo root = parent of the loopeng package.
ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = Path(os.environ.get("LOOP_CONFIG_DIR", ROOT / "config"))

_ENV_RE = re.compile(r"\$\{(?P<name>[A-Z0-9_]+)(?::-(?P<default>[^}]*))?\}")


def _expand(value):
    """Recursively expand ${VAR} / ${VAR:-default} in strings within a tree."""
    if isinstance(value, str):
        def repl(m: re.Match) -> str:
            return os.environ.get(m.group("name"), m.group("default") or "")
        return _ENV_RE.sub(repl, value)
    if isinstance(value, dict):
        return {k: _expand(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand(v) for v in value]
    return value


def _load_yaml(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as f:
        return _expand(yaml.safe_load(f) or {})


@dataclass
class GatewayCfg:
    base_url: str
    api_key: str
    timeout_s: int
    max_retries: int


@dataclass
class LoopCfg:
    heartbeat_seconds: int
    max_tasks: int
    max_attempts: int
    command_timeout_s: int


@dataclass
class SecurityCfg:
    reviewer_model: str
    block_severity: str


@dataclass
class NotifyCfg:
    provider: str
    telegram: dict = field(default_factory=dict)
    ntfy: dict = field(default_factory=dict)


@dataclass
class Paths:
    home: Path

    @property
    def db(self) -> Path:
        return self.home / "state.db"

    @property
    def workspaces(self) -> Path:
        return self.home / "workspaces"

    @property
    def outputs(self) -> Path:
        return self.home / "outputs"

    @property
    def logs(self) -> Path:
        return self.home / "logs"

    @property
    def repos(self) -> Path:
        """Mirror clones, one per repo-backed project (Milestone B)."""
        return self.home / "repos"

    @property
    def state_md(self) -> Path:
        return self.home / "STATE.md"

    def ensure(self) -> None:
        for p in (self.home, self.workspaces, self.outputs, self.logs):
            p.mkdir(parents=True, exist_ok=True)


@dataclass
class Config:
    gateway: GatewayCfg
    loop: LoopCfg
    security: SecurityCfg
    notify: NotifyCfg
    paths: Paths
    projects: dict[str, ProjectConfig]

    def project(self, project_id: str) -> ProjectConfig:
        if project_id not in self.projects:
            raise KeyError(
                f"unknown project '{project_id}'. Known: {sorted(self.projects)}")
        return self.projects[project_id]


def _load_projects() -> dict[str, ProjectConfig]:
    projects: dict[str, ProjectConfig] = {}
    proj_dir = CONFIG_DIR / "projects"
    for path in sorted(proj_dir.glob("*.yaml")):
        d = _load_yaml(path)
        repo = None
        rd = d.get("repository")
        if rd and rd.get("url"):
            repo = RepoConfig(
                url=rd["url"],
                base_branch=rd.get("base_branch", "main"),
                branch_prefix=rd.get("branch_prefix", "looper/task-"),
                publish=rd.get("publish", "pull_request"),
                commit_author_name=rd.get("commit_author_name", "looper"),
                commit_author_email=rd.get(
                    "commit_author_email",
                    "looper@users.noreply.github.com"),
                token_env=rd.get("token_env", "GITHUB_TOKEN"),
                allowed_credential_hosts=list(
                    rd.get("allowed_credential_hosts", [])),
            )
        pc = ProjectConfig(
            id=d["id"],
            name=d.get("name", d["id"]),
            leader=d["leader"],
            worker=d["worker"],
            worker_concurrency=int(d.get("worker_concurrency", 3)),
            effort=d.get("effort", "high"),
            verify=list(d.get("verify", [])),
            require_approval=bool(d.get("require_approval", True)),
            approval_mode=str(d.get("approval_mode", "")),
            repository=repo,
        )
        projects[pc.id] = pc
    return projects


_cache: Config | None = None


def load(force: bool = False) -> Config:
    """Load (and cache) the full platform configuration."""
    global _cache
    if _cache is not None and not force:
        return _cache

    p = _load_yaml(CONFIG_DIR / "platform.yaml")
    home = Path(p["paths"]["home"]).resolve()
    cfg = Config(
        gateway=GatewayCfg(
            base_url=p["gateway"]["base_url"].rstrip("/"),
            api_key=p["gateway"]["api_key"],
            timeout_s=int(p["gateway"]["timeout_s"]),
            max_retries=int(p["gateway"]["max_retries"]),
        ),
        loop=LoopCfg(
            heartbeat_seconds=int(p["loop"]["heartbeat_seconds"]),
            max_tasks=int(p["loop"]["max_tasks"]),
            max_attempts=int(p["loop"]["max_attempts"]),
            command_timeout_s=int(p["loop"]["command_timeout_s"]),
        ),
        security=SecurityCfg(
            reviewer_model=p["security"]["reviewer_model"],
            block_severity=p["security"]["block_severity"],
        ),
        notify=NotifyCfg(
            provider=p["notify"]["provider"],
            telegram=p["notify"].get("telegram", {}),
            ntfy=p["notify"].get("ntfy", {}),
        ),
        paths=Paths(home=home),
        projects=_load_projects(),
    )
    _cache = cfg
    return cfg
