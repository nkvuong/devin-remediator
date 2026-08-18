"""Pydantic boundary models. `extra="forbid"` on our own inbound boundaries
(webhook, manual trigger, fixture); `extra="ignore"` on third-party Devin API
responses, which may add fields we don't consume.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

IssueKind = Literal["security", "deps", "coverage", "refactor", "bug"]


class PullRequestRef(BaseModel):
    model_config = ConfigDict(extra="ignore")

    pr_url: str
    number: int | None = None
    title: str | None = None
    pr_state: str | None = None

    @property
    def pr_number(self) -> int | None:
        """Extract the PR number from the URL (v3 doesn't return it directly)."""
        if self.number is not None:
            return self.number
        # https://github.com/{owner}/{repo}/pull/{number}
        return int(self.pr_url.rstrip("/").split("/pull/")[-1]) if "/pull/" in self.pr_url else None


class CreateSessionResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    session_id: str
    url: str | None = None
    status: str | None = None


class SessionStatus(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status: str
    url: str | None = None
    status_detail: str | None = None
    pull_requests: list[PullRequestRef] = Field(default_factory=list)


class SessionMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    # v3 message envelope fields.
    event_id: str | None = None
    source: str | None = None
    message: str | None = None
    created_at: int | str | None = None  # v3 may emit epoch int or ISO-8601 string


class GitHubLabel(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str


class GitHubIssue(BaseModel):
    model_config = ConfigDict(extra="ignore")

    number: int
    title: str
    body: str | None = None
    labels: list[GitHubLabel] = Field(default_factory=list)


class GitHubWebhookPayload(BaseModel):
    """Inbound webhook from GitHub. Third-party boundary — ignore unknown fields."""

    model_config = ConfigDict(extra="ignore")

    action: str
    issue: GitHubIssue
    label: GitHubLabel | None = None  # present on `labeled`/`unlabeled` actions


class ManualTriggerPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    issue_number: int
    kind: IssueKind
    title: str = ""
    body: str = ""


class ResumePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    issue_number: int
    message: str


class IssueFixture(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: IssueKind
    title: str
    labels: list[str]
    body: str
