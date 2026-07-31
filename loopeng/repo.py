"""Git repository support — persistent codebase editing.

Turns a task from "generate files into an empty folder" into "check out a real
repository, modify it, and propose the change".

Design:
  * A per-project **mirror cache** (`data/repos/<project>.git`) is fetched once
    and reused, so repeated tasks don't re-download the whole history.
  * Each task gets its **own clone** from that mirror into its workspace, on a
    fresh branch. Tasks are therefore fully isolated and safe to run in
    parallel — no shared checkout to corrupt.
  * The auth token is passed per-command via `http.extraheader` so it is never
    written into `.git/config`, never stored on disk, and is redacted from all
    captured output.

Only `git` is required; there is no Python git dependency.
"""

from __future__ import annotations

import asyncio
import base64
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from .models import RepoConfig, StepResult
from .observability import trace

_MAX_OUTPUT = 20_000

# Hosts the access token may be sent to. The token is attached to git clone and
# push, which contact the *configured* URL — so an unvalidated URL would leak
# the credential to an arbitrary host. Defence in depth: today the URL comes
# from the operator's own config, but a future web console or task-supplied URL
# would make that exploitable, so we fail closed now.
_DEFAULT_CREDENTIAL_HOSTS = {"github.com", "www.github.com"}


class GitError(RuntimeError):
    pass


class UntrustedRepositoryHost(GitError):
    """Refused to send credentials to a host that is not allow-listed."""


def _credential_host_allowed(url: str, extra_hosts: frozenset[str] = frozenset()) -> bool:
    """True if the token may be sent to this URL's host.

    Local paths (used by tests and `--local` clones) carry no credentials and
    are always allowed; only network URLs are checked.
    """
    parsed = urlparse(url)
    if parsed.scheme in ("", "file"):
        return True                      # local path — nothing transmitted
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "ssh" or url.startswith("git@"):
        # SSH uses the user's own key agent, not our token.
        return True
    return host in (_DEFAULT_CREDENTIAL_HOSTS | {h.lower() for h in extra_hosts})


def _redact(text: str, secrets: list[str]) -> str:
    for s in secrets:
        if s:
            text = text.replace(s, "***REDACTED***")
    return text


@dataclass
class GitRunner:
    """Runs git commands without a shell, with token redaction."""

    token: str = ""
    timeout: int = 600

    def _auth_args(self) -> list[str]:
        if not self.token:
            return []
        # x-access-token is GitHub's convention for PAT-over-basic.
        blob = base64.b64encode(f"x-access-token:{self.token}".encode()).decode()
        return ["-c", f"http.extraheader=AUTHORIZATION: basic {blob}"]

    async def run(self, args: list[str], cwd: Path | None = None,
                  auth: bool = False) -> StepResult:
        cmd = ["git"]
        if auth:
            cmd += self._auth_args()
        cmd += args
        env = dict(os.environ)
        env["GIT_TERMINAL_PROMPT"] = "0"     # never hang waiting for credentials
        env["GIT_ASKPASS"] = "echo"
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(cwd) if cwd else None,
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            stdin=asyncio.subprocess.DEVNULL,
        )
        try:
            raw, _ = await asyncio.wait_for(proc.communicate(), timeout=self.timeout)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return StepResult(False, f"git {args[0]}: timed out after {self.timeout}s")
        out = _redact(raw.decode("utf-8", errors="replace"), [self.token])
        if len(out) > _MAX_OUTPUT:
            out = out[:_MAX_OUTPUT] + "\n[output truncated]"
        return StepResult(proc.returncode == 0, out)

    async def must(self, args: list[str], cwd: Path | None = None,
                   auth: bool = False) -> str:
        r = await self.run(args, cwd, auth)
        if not r.ok:
            raise GitError(f"git {' '.join(args[:2])} failed:\n{r.output}")
        return r.output


class Repository:
    """A project's git repository: mirror cache + per-task working clones."""

    def __init__(self, cfg: RepoConfig, cache_dir: Path,
                 token: str = "",  # nosec B107 - empty default; real value comes
                                   # from the environment, never from source
                 timeout: int = 600):
        # Fail closed BEFORE any network call: never hand the token to a host
        # that is not explicitly trusted.
        if token and not _credential_host_allowed(
                cfg.url, frozenset(cfg.allowed_credential_hosts)):
            host = urlparse(cfg.url).hostname or cfg.url
            raise UntrustedRepositoryHost(
                f"refusing to send the access token to '{host}'. Only "
                f"github.com is trusted by default. If this is a GitHub "
                f"Enterprise host, add it to the project's "
                f"`repository.allowed_credential_hosts`.")
        self._cfg = cfg
        self._cache = cache_dir
        self._git = GitRunner(token=token, timeout=timeout)

    @property
    def config(self) -> RepoConfig:
        return self._cfg

    def _mirror_path(self, project_id: str) -> Path:
        return self._cache / f"{project_id}.git"

    async def sync_mirror(self, project_id: str) -> Path:
        """Create or refresh the local mirror of the remote repository."""
        mirror = self._mirror_path(project_id)
        self._cache.mkdir(parents=True, exist_ok=True)
        if (mirror / "HEAD").exists():
            r = await self._git.run(["--git-dir", str(mirror), "fetch", "--prune",
                                     "origin", "+refs/heads/*:refs/heads/*"],
                                    auth=True)
            if not r.ok:  # a corrupt cache should not wedge the project
                trace("repo.mirror_refetch", project=project_id)
                shutil.rmtree(mirror, ignore_errors=True)
            else:
                trace("repo.mirror_synced", project=project_id)
                return mirror
        await self._git.must(["clone", "--mirror", self._cfg.url, str(mirror)],
                             auth=True)
        trace("repo.mirror_created", project=project_id, url=self._cfg.url)
        return mirror

    async def checkout_task(self, project_id: str, workspace: Path,
                            task_id: str) -> str:
        """Clone the mirror into the task workspace on a fresh branch.

        Returns the created branch name.
        """
        mirror = await self.sync_mirror(project_id)
        # workspace already exists (created by the loop) — clone into it
        if any(workspace.iterdir()):
            shutil.rmtree(workspace, ignore_errors=True)
            workspace.mkdir(parents=True, exist_ok=True)
        await self._git.must(["clone", "--local", str(mirror), str(workspace)])
        base = self._cfg.base_branch
        await self._git.must(["checkout", base], cwd=workspace)
        # point origin at the real remote so push works
        await self._git.must(["remote", "set-url", "origin", self._cfg.url],
                             cwd=workspace)
        branch = f"{self._cfg.branch_prefix}{task_id}"
        await self._git.must(["checkout", "-b", branch], cwd=workspace)
        self._write_local_excludes(workspace)
        trace("repo.checked_out", project=project_id, branch=branch, base=base)
        return branch

    @staticmethod
    def _write_local_excludes(workspace: Path) -> None:
        """Keep build/test artifacts out of the commit.

        Verification commands (pytest, compileall, npm) litter the checkout with
        caches. Without this, `git add -A` would sweep them into the pull
        request. `.git/info/exclude` is local-only: it never appears in the diff
        and never modifies the target repository's own .gitignore.
        """
        patterns = [
            "__pycache__/", "*.py[cod]", ".pytest_cache/", ".mypy_cache/",
            ".ruff_cache/", ".tox/", ".coverage", "htmlcov/",
            "node_modules/", ".venv/", "venv/", "*.egg-info/",
            "dist/", "build/", ".DS_Store", "Thumbs.db",
        ]
        exclude = workspace / ".git" / "info" / "exclude"
        try:
            exclude.parent.mkdir(parents=True, exist_ok=True)
            prior = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
            exclude.write_text(
                prior + "\n# added by Looper (local only)\n"
                + "\n".join(patterns) + "\n", encoding="utf-8")
        except OSError:
            pass  # non-fatal: worst case a cache file appears in the diff

    async def has_changes(self, workspace: Path) -> bool:
        r = await self._git.run(["status", "--porcelain"], cwd=workspace)
        return bool(r.output.strip())

    # The authored-file list must outlive the process: a task pauses at the
    # human approval gate and is published on a LATER daemon heartbeat, so the
    # in-memory change set is gone by then. `.git/` is never committed, which
    # makes it the natural place to keep it alongside the checkout.
    _AUTHORED_FILE = "looper-authored.txt"

    @classmethod
    def save_authored(cls, workspace: Path, paths: list[str]) -> None:
        try:
            target = workspace / ".git" / cls._AUTHORED_FILE
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("\n".join(sorted(paths)), encoding="utf-8")
        except OSError:
            pass

    @classmethod
    def load_authored(cls, workspace: Path) -> list[str] | None:
        try:
            target = workspace / ".git" / cls._AUTHORED_FILE
            if not target.exists():
                return None
            return [ln for ln in
                    target.read_text(encoding="utf-8").splitlines() if ln.strip()]
        except OSError:
            return None

    async def _stage(self, workspace: Path, paths: list[str] | None) -> None:
        """Stage exactly what the agents wrote — never a blanket `add -A`.

        Verification commands (pytest, compileall, npm) can create arbitrary
        files in the checkout. Staging only the agent-authored paths guarantees
        the commit contains the intended change and nothing else.
        """
        await self._git.run(["reset"], cwd=workspace)   # clear any prior index
        if paths:
            # `--` prevents a path being read as a revision; ignore-missing
            # tolerates a file the worker named but did not create.
            await self._git.run(["add", "--", *paths], cwd=workspace)
        else:
            await self._git.run(["add", "-A"], cwd=workspace)

    async def diff(self, workspace: Path, paths: list[str] | None = None,
                   max_chars: int = 40_000) -> str:
        """Staged diff vs the base branch — what the task actually changed."""
        await self._stage(workspace, paths)
        stat = (await self._git.run(["diff", "--cached", "--stat"],
                                    cwd=workspace)).output
        body = (await self._git.run(["diff", "--cached"], cwd=workspace)).output
        if len(body) > max_chars:
            body = body[:max_chars] + "\n[diff truncated]"
        return f"{stat}\n\n{body}".strip()

    async def commit_and_push(self, workspace: Path, branch: str, message: str,
                              paths: list[str] | None = None) -> StepResult:
        await self._stage(workspace, paths)
        status = await self._git.run(["diff", "--cached", "--name-only"],
                                     cwd=workspace)
        changed = [ln for ln in status.output.splitlines() if ln.strip()]
        if not changed:
            return StepResult(False, "no changes to commit")
        await self._git.must(["-c", f"user.name={self._cfg.commit_author_name}",
                              "-c", f"user.email={self._cfg.commit_author_email}",
                              "commit", "-m", message], cwd=workspace)
        r = await self._git.run(["push", "-u", "origin", branch], cwd=workspace,
                                auth=True)
        trace("repo.pushed", branch=branch, ok=r.ok, files=len(changed))
        return r

    async def file_tree(self, workspace: Path, limit: int = 400) -> str:
        """Tracked-file listing — cheap orientation for the leader on big repos."""
        r = await self._git.run(["ls-files"], cwd=workspace)
        files = [ln for ln in r.output.splitlines() if ln.strip()]
        shown = files[:limit]
        out = "\n".join(shown)
        if len(files) > limit:
            out += f"\n... and {len(files) - limit} more files"
        return out
