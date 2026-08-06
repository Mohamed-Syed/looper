"""Discovery — the DISCOVER step of the outer engine.

A pluggable seam for "find the next task." The default `QueueSource` pulls
human-submitted tasks from the queue. `GitHubIssuesSource` turns open issues
in a configured GitHub repo into tasks (roadmap item: external discovery),
and the daemon chains every configured source. The abstraction lets future
autonomous sources (scheduled work, leader-suggested follow-ups, webhook
triggers) drop in without touching the engine.
"""

from __future__ import annotations

import json
import urllib.request
from abc import ABC, abstractmethod

from .models import Task
from .observability import trace
from .state import Store


class DiscoverySource(ABC):
    @abstractmethod
    def discover(self, limit: int) -> list[Task]:
        """Return up to `limit` tasks ready to run (already claimed/owned)."""


class QueueSource(DiscoverySource):
    """Default source: claim pending tasks from the shared queue."""

    def __init__(self, store: Store):
        self._store = store

    def discover(self, limit: int) -> list[Task]:
        return self._store.claim_pending(limit)


class GitHubIssuesSource(DiscoverySource):
    """Discover open GitHub issues (one configured repo) as tasks.

    Enabled by setting `LOOPER_GH_ISSUES_REPO` (e.g. "Mohamed-Syed/looper").
    Every open issue becomes a task with a STABLE id `gh-<number>`, so the
    state DB dedupes naturally: an issue already imported (any status) is
    skipped on later heartbeats. Pull requests are ignored. Auth via
    `LOOPER_GH_ISSUES_TOKEN` or `GITHUB_TOKEN` — optional for public repos,
    but a token avoids the anonymous rate limit.
    """

    def __init__(self, store: Store, *, repo: str,
                 project: str = "project1", loop: str = "linear",
                 token: str = "", fetch=None, max_issues: int = 25):
        self._store = store
        self._repo = repo
        self._project = project
        self._loop = loop
        self._token = token
        self._fetch = fetch or self._fetch_issues
        self._max = max_issues

    @staticmethod
    def _fetch_issues(repo: str, token: str, limit: int) -> list:
        url = (f"https://api.github.com/repos/{repo}/issues"
               f"?state=open&per_page={limit}")
        headers = {"Accept": "application/vnd.github+json",
                   "User-Agent": "looper-autonomous-engine"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))

    def discover(self, limit: int) -> list[Task]:
        try:
            issues = self._fetch(self._repo, self._token, self._max)
        except Exception as exc:  # noqa: BLE001 — a broken source never kills the heartbeat
            trace("discover.github.error", repo=self._repo,
                  error=str(exc)[:160])
            return []
        claimed: list[Task] = []
        for issue in issues or []:
            if not isinstance(issue, dict) or "pull_request" in issue:
                continue                      # PRs are not tasks
            number = issue.get("number")
            if not number:
                continue
            tid = f"gh-{number}"
            if self._store.get(tid) is not None:
                continue                      # already imported — dedupe
            title = (issue.get("title") or "").strip()
            body = (issue.get("body") or "").strip()
            desc = f"GitHub issue #{number} ({self._repo}): {title}"
            if body:
                desc += f"\n\n{body[:4000]}"
            task = Task(id=tid, project_id=self._project, loop=self._loop,
                        description=desc)
            self._store.add(task)
            claimed.append(task)
            if len(claimed) >= limit:
                break
        return claimed
