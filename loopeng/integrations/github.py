"""GitHub integration — opens pull requests for completed tasks.

Uses the REST API directly over httpx so the project gains no new dependency.
The token is read from the environment, sent only in an Authorization header,
and never logged.

Required token scope: `repo` (classic PAT) or Contents+Pull requests
read/write (fine-grained PAT).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import httpx

from ..observability import trace

_API = "https://api.github.com"

# Accepts https://github.com/owner/repo(.git) and git@github.com:owner/repo.git
_URL_RE = re.compile(
    r"(?:https?://[^/]+/|git@[^:]+:)(?P<owner>[^/]+)/(?P<repo>[^/]+?)(?:\.git)?/?$")


def parse_repo_url(url: str) -> tuple[str, str]:
    """Return (owner, repo) for a GitHub URL. Raises ValueError if unparseable."""
    m = _URL_RE.search(url.strip())
    if not m:
        raise ValueError(f"cannot parse owner/repo from URL: {url!r}")
    return m.group("owner"), m.group("repo")


@dataclass
class PullRequest:
    number: int
    url: str
    state: str = "open"


class GitHubClient:
    def __init__(self, token: str, timeout: int = 60):
        if not token:
            raise ValueError("GitHub token is required to open pull requests")
        self._client = httpx.AsyncClient(
            base_url=_API,
            timeout=timeout,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )

    async def create_pull_request(self, repo_url: str, head: str, base: str,
                                  title: str, body: str) -> PullRequest:
        owner, repo = parse_repo_url(repo_url)
        resp = await self._client.post(
            f"/repos/{owner}/{repo}/pulls",
            json={"title": title[:250], "head": head, "base": base,
                  "body": body[:60000]},
        )
        if resp.status_code == 422:
            # Most common cause: a PR for this head already exists — reuse it.
            existing = await self._find_open_pr(owner, repo, head)
            if existing:
                trace("github.pr_exists", number=existing.number)
                return existing
        resp.raise_for_status()
        data = resp.json()
        pr = PullRequest(number=data["number"], url=data["html_url"])
        trace("github.pr_created", number=pr.number, url=pr.url)
        return pr

    async def _find_open_pr(self, owner: str, repo: str,
                            head: str) -> PullRequest | None:
        resp = await self._client.get(
            f"/repos/{owner}/{repo}/pulls",
            params={"state": "open", "head": f"{owner}:{head}"})
        if resp.status_code != 200:
            return None
        items = resp.json()
        if not items:
            return None
        return PullRequest(number=items[0]["number"], url=items[0]["html_url"])

    async def verify_access(self, repo_url: str) -> tuple[bool, str]:
        """Cheap pre-flight so auth problems surface before a task runs."""
        try:
            owner, repo = parse_repo_url(repo_url)
        except ValueError as exc:
            return False, str(exc)
        resp = await self._client.get(f"/repos/{owner}/{repo}")
        if resp.status_code == 200:
            perms = resp.json().get("permissions", {})
            if not perms.get("push", False):
                return False, "token lacks push permission on this repository"
            return True, "ok"
        if resp.status_code == 404:
            return False, "repository not found, or token cannot see it"
        if resp.status_code in (401, 403):
            return False, "token rejected (invalid, expired, or missing scope)"
        return False, f"unexpected status {resp.status_code}"

    async def aclose(self) -> None:
        await self._client.aclose()
