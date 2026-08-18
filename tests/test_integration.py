from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from pathlib import Path

import httpx2
import pytest
from asgi_lifespan import LifespanManager
from httpx2 import ASGITransport

from remediator.app import app
from remediator.config import settings

ROOT = Path(__file__).resolve().parent.parent

SIM_ENV = {
    "SIMULATE": "1",
    "POLL_INTERVAL_SECONDS": "1",
    "DB_PATH": ":memory:",
    "SUPERSET_FORK": "test-org/superset",
    "SUPERSET_DEFAULT_BRANCH": "master",
    "DEVIN_API_KEY": "cog-test",
    "DEVIN_ORG_ID": "org-test",
    "GITHUB_TOKEN": "",
    "GITHUB_WEBHOOK_SECRET": "test-secret",
}


@pytest.fixture
async def sim_client(monkeypatch):
    """ASGI client with SIMULATE=1 and a fast poll interval. Runs the lifespan."""
    for k, v in SIM_ENV.items():
        monkeypatch.setattr(settings, k.lower(), v if not v.isdigit() else int(v))
    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with httpx2.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client


@pytest.mark.asyncio
async def test_trigger_seeds_and_succeeds(sim_client):
    """POST /trigger → 200, seeds jobs; poller drives them to succeeded with PR links."""
    client = sim_client
    resp = await client.post("/trigger")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "seeded"
    assert data["count"] == "4"

    # Let the poller run (1s interval, needs 3 polls to reach exit).
    await asyncio.sleep(5)

    runs = (await client.get("/api/runs")).json()
    assert len(runs) == 4
    for job in runs:
        assert job["status"] == "succeeded"
        assert job["pr_url"] is not None
        assert "pull/" in job["pr_url"]


@pytest.mark.asyncio
async def test_webhook_with_realistic_payload(sim_client):
    """Webhook with extra top-level GitHub fields (extra='ignore') → 200, not 500."""
    payload = {
        "action": "labeled",
        "issue": {
            "number": 42,
            "title": "Test issue",
            "body": "Fix something",
            "labels": [{"name": "devin-remediate"}, {"name": "security"}],
        },
        "label": {"name": "devin-remediate"},
        "repository": {"id": 123, "name": "superset", "full_name": "test-org/superset"},
        "sender": {"login": "test-user", "id": 456, "type": "User"},
        "organization": {"login": "test-org", "id": 789},
        "installation": {"id": 999, "node_id": "O_kgABC"},
    }
    body = json.dumps(payload).encode()
    signature = "sha256=" + hmac.new(b"test-secret", body, hashlib.sha256).hexdigest()

    client = sim_client
    resp = await client.post(
        "/webhook/github",
        content=body,
        headers={
            "X-Hub-Signature-256": signature,
            "X-GitHub-Event": "issues",
            "Content-Type": "application/json",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "enqueued"


@pytest.mark.asyncio
async def test_webhook_rejects_bad_signature(sim_client):
    client = sim_client
    resp = await client.post(
        "/webhook/github",
        content=b'{"action":"labeled"}',
        headers={
            "X-Hub-Signature-256": "sha256=invalid",
            "X-GitHub-Event": "issues",
            "Content-Type": "application/json",
        },
    )
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_healthz(sim_client):
    client = sim_client
    resp = await client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
