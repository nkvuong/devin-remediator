from __future__ import annotations

import httpx2
import structlog

from remediator.clients import PooledClient
from remediator.config import Settings

log = structlog.get_logger()


class GitHubClient(PooledClient):
    """GitHub REST client with a long-lived connection pool."""

    def __init__(self, settings: Settings) -> None:
        self.s = settings
        if not settings.github_token:
            log.warning("github_token_missing", msg="GitHub writes disabled (comment/close no-op)")
        self._client: httpx2.AsyncClient | None = None

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.s.github_token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    async def comment_on_issue(self, issue_number: int, body: str) -> None:
        if not self.s.github_token:
            return
        url = f"https://api.github.com/repos/{self.s.superset_fork}/issues/{issue_number}/comments"
        await self._client_or_raise().post(url, json={"body": body})

    async def close_issue(self, issue_number: int) -> None:
        if not self.s.github_token:
            return
        url = f"https://api.github.com/repos/{self.s.superset_fork}/issues/{issue_number}"
        await self._client_or_raise().patch(url, json={"state": "closed"})

    async def get_pr_changed_files(self, pr_number: int) -> int | None:
        """Return the changed_files count for a PR, or None if unavailable."""
        if not self.s.github_token:
            return None
        url = f"https://api.github.com/repos/{self.s.superset_fork}/pulls/{pr_number}"
        resp = await self._client_or_raise().get(url)
        if resp.status_code >= 300:
            log.warning("pr_fetch_failed", pr_number=pr_number, status=resp.status_code)
            return None
        return resp.json().get("changed_files")
