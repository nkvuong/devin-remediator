from __future__ import annotations

import httpx2

from remediator.config import Settings


class GitHubClient:
    def __init__(self, settings: Settings) -> None:
        self.s = settings

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.s.github_token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    async def comment_on_issue(self, issue_number: int, body: str) -> None:
        if not self.s.github_token:
            return  # no-op in local/dev without a token
        url = f"https://api.github.com/repos/{self.s.superset_fork}/issues/{issue_number}/comments"
        async with httpx2.AsyncClient(timeout=30) as client:
            await client.post(url, headers=self._headers(), json={"body": body})

    async def close_issue(self, issue_number: int) -> None:
        if not self.s.github_token:
            return
        url = f"https://api.github.com/repos/{self.s.superset_fork}/issues/{issue_number}"
        async with httpx2.AsyncClient(timeout=30) as client:
            await client.patch(url, headers=self._headers(), json={"state": "closed"})
