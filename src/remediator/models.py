"""Pydantic boundary models. `extra="forbid"` on our own inbound boundaries
(webhook, manual trigger, fixture); `extra="ignore"` on third-party Devin API
responses, which may add fields we don't consume.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

IssueKind = Literal["security", "deps", "coverage", "refactor"]


class CreateSessionResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    session_id: str
    url: str | None = None
    status: str | None = None


class SessionStatus(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status: str
    url: str | None = None


class SessionMessage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    type: str | None = None
    message: str | None = None
    timestamp: str | None = None
    # Devin attaches PR links as structured messages; carry the raw payload through.
    data: dict[str, object] | None = None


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
    """Inbound webhook from GitHub. Strict — we own this boundary."""

    model_config = ConfigDict(extra="forbid")

    action: str
    issue: GitHubIssue


class ManualTriggerPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    issue_number: int
    kind: IssueKind
    title: str = ""
    body: str = ""


class IssueFixture(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: IssueKind
    title: str
    labels: list[str]
    body: str
