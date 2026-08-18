from __future__ import annotations

import json
from pathlib import Path

import httpx2
from pydantic import TypeAdapter

from remediator.config import Settings
from remediator.models import CreateSessionResponse, SessionMessage, SessionStatus

# In simulate mode, fixture files map `<session_id>.session.json` / `.messages.json`.
SIM_DIR = Path(__file__).resolve().parent.parent.parent / "sim" / "fixtures"

_messages_adapter: TypeAdapter[list[SessionMessage]] = TypeAdapter(list[SessionMessage])


class DevinError(RuntimeError):
    pass


class DevinClient:
    def __init__(self, settings: Settings) -> None:
        self.s = settings
        self.simulate = settings.simulate
        self._sim_cursor: dict[str, int] = {}

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.s.devin_api_key}",
            "Content-Type": "application/json",
        }

    async def create_session(self, prompt: str) -> CreateSessionResponse:
        if self.simulate:
            sid = f"devin-sim-{abs(hash(prompt)) % 10**10}"
            return CreateSessionResponse(
                session_id=sid,
                url=f"https://app.devin.ai/sessions/{sid}",
                status="running",
            )

        async with httpx2.AsyncClient(timeout=60) as client:
            resp = await client.post(
                self.s.sessions_url,
                headers=self._headers(),
                json={"prompt": prompt},
            )
            if resp.status_code >= 300:
                raise DevinError(f"create session failed: {resp.status_code} {resp.text}")
            return CreateSessionResponse.model_validate(resp.json())

    async def get_session(self, session_id: str) -> SessionStatus:
        if self.simulate:
            return self._sim_session(session_id)

        async with httpx2.AsyncClient(timeout=30) as client:
            resp = await client.get(self.s.session_url(session_id), headers=self._headers())
            if resp.status_code >= 300:
                raise DevinError(f"get session failed: {resp.status_code} {resp.text}")
            return SessionStatus.model_validate(resp.json())

    async def get_messages(self, session_id: str) -> list[SessionMessage]:
        if self.simulate:
            return self._sim_messages(session_id)

        async with httpx2.AsyncClient(timeout=30) as client:
            resp = await client.get(
                self.s.session_messages_url(session_id), headers=self._headers()
            )
            if resp.status_code >= 300:
                raise DevinError(f"get messages failed: {resp.status_code} {resp.text}")
            data = resp.json()
            messages = data.get("messages", data) if isinstance(data, dict) else data
            return _messages_adapter.validate_python(messages)

    def _sim_session(self, session_id: str) -> SessionStatus:
        fixture = SIM_DIR / f"{session_id}.session.json"
        if fixture.exists():
            return SessionStatus.model_validate(json.loads(fixture.read_text()))
        # Deterministic synthetic progression: running -> running -> exit.
        self._sim_cursor[session_id] = self._sim_cursor.get(session_id, 0) + 1
        if self._sim_cursor[session_id] >= 3:
            return SessionStatus(
                status="exit",
                url=f"https://github.com/{self.s.superset_fork}/pull/sim-{session_id}",
            )
        return SessionStatus(status="running")

    def _sim_messages(self, session_id: str) -> list[SessionMessage]:
        fixture = SIM_DIR / f"{session_id}.messages.json"
        if fixture.exists():
            return _messages_adapter.validate_python(json.loads(fixture.read_text()))
        return [
            SessionMessage(type="message", message="Analyzed the issue and searched the codebase."),
            SessionMessage(type="command", message="rg 'sqlExpression' superset/security/"),
            SessionMessage(
                type="message", message="Fixed unsafe call sites and added regression tests."
            ),
            SessionMessage(type="pr", message="Opened PR"),
        ]
