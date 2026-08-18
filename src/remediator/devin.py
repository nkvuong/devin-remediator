from __future__ import annotations

import hashlib
import json
from pathlib import Path

import httpx2
from pydantic import TypeAdapter

from remediator.clients import PooledClient
from remediator.config import Settings
from remediator.models import CreateSessionResponse, PullRequestRef, SessionMessage, SessionStatus

# In simulate mode, fixture files map `<session_id>.session.json` / `.messages.json`.
# See sim/fixtures/README.md — these are shape references, not wired into the live sim flow.
SIM_DIR = Path(__file__).resolve().parent.parent.parent / "sim" / "fixtures"

_messages_adapter: TypeAdapter[list[SessionMessage]] = TypeAdapter(list[SessionMessage])


class DevinError(RuntimeError):
    pass


class DevinClient(PooledClient):
    """Devin v3 API client with a long-lived connection pool."""

    def __init__(self, settings: Settings) -> None:
        self.s = settings
        self.simulate = settings.simulate
        self._sim_cursor: dict[str, int] = {}
        self._client: httpx2.AsyncClient | None = None

    async def start(self) -> None:
        await super().start(timeout=60)

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.s.devin_api_key}",
            "Content-Type": "application/json",
        }

    async def create_session(self, prompt: str) -> CreateSessionResponse:
        if self.simulate:
            sid = f"devin-sim-{hashlib.sha1(prompt.encode()).hexdigest()[:10]}"  # noqa: S324
            return CreateSessionResponse(
                session_id=sid,
                url=f"https://app.devin.ai/sessions/{sid}",
                status="running",
            )

        resp = await self._client_or_raise().post(self.s.sessions_url, json={"prompt": prompt})
        if resp.status_code >= 300:
            raise DevinError(f"create session failed: {resp.status_code} {resp.text}")
        return CreateSessionResponse.model_validate(resp.json())

    async def get_session(self, session_id: str) -> SessionStatus:
        if self.simulate:
            return self._sim_session(session_id)

        resp = await self._client_or_raise().get(self.s.session_url(session_id))
        if resp.status_code >= 300:
            raise DevinError(f"get session failed: {resp.status_code} {resp.text}")
        return SessionStatus.model_validate(resp.json())

    async def get_messages(self, session_id: str) -> list[SessionMessage]:
        if self.simulate:
            return self._sim_messages(session_id)

        resp = await self._client_or_raise().get(self.s.session_messages_url(session_id))
        if resp.status_code >= 300:
            raise DevinError(f"get messages failed: {resp.status_code} {resp.text}")
        data = resp.json()
        # v3 wraps messages in {"items": [...], "end_cursor", "has_next_page", ...}.
        items = data.get("items", data) if isinstance(data, dict) else data
        return _messages_adapter.validate_python(items)

    async def send_message(self, session_id: str, message: str) -> SessionStatus:
        """Send a user message into a running/suspended session (unblock Devin)."""
        if self.simulate:
            self._sim_cursor[session_id] = 0  # reset progression so it runs again
            return SessionStatus(status="running")

        resp = await self._client_or_raise().post(
            self.s.session_messages_url(session_id), json={"message": message}
        )
        if resp.status_code >= 300:
            raise DevinError(f"send message failed: {resp.status_code} {resp.text}")
        # Tolerate 204/empty bodies — Devin may acknowledge without a session envelope.
        if not resp.content:
            return SessionStatus(status="running")
        return SessionStatus.model_validate(resp.json())

    def _sim_session(self, session_id: str) -> SessionStatus:
        fixture = SIM_DIR / f"{session_id}.session.json"
        if fixture.exists():
            return SessionStatus.model_validate(json.loads(fixture.read_text()))
        # Deterministic synthetic progression: running -> running -> exit.
        self._sim_cursor[session_id] = self._sim_cursor.get(session_id, 0) + 1
        if self._sim_cursor[session_id] >= 3:
            pr_url = f"https://github.com/{self.s.superset_fork}/pull/sim-{session_id}"
            return SessionStatus(
                status="exit",
                url=pr_url,
                pull_requests=[
                    PullRequestRef(
                        pr_url=pr_url,
                        number=int(abs(hash(session_id)) % 9000) + 1000,
                        pr_state="open",
                    )
                ],
            )
        return SessionStatus(status="running")

    def _sim_messages(self, session_id: str) -> list[SessionMessage]:
        fixture = SIM_DIR / f"{session_id}.messages.json"
        if fixture.exists():
            return _messages_adapter.validate_python(json.loads(fixture.read_text()))
        return [
            SessionMessage(source="user", message="Remediate the security finding."),
            SessionMessage(source="devin", message="Analyzed the issue and searched the codebase."),
            SessionMessage(
                source="devin", message="Fixed unsafe call sites and added regression tests."
            ),
            SessionMessage(source="devin", message="Opened PR."),
        ]
