"""Third-party integrations (GitHub today; others can follow the same shape)."""

from .github import GitHubClient, PullRequest, parse_repo_url

__all__ = ["GitHubClient", "PullRequest", "parse_repo_url"]
