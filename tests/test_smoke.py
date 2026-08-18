from __future__ import annotations

import json
from pathlib import Path

import pytest

from remediator.config import Settings
from remediator.models import SessionStatus
from remediator.poller import _classify, _pr_ref
from remediator.prompts import render_prompt
from remediator.webhooks import verify_github_signature

ROOT = Path(__file__).resolve().parent.parent


def test_prompt_templates_render_for_each_kind():
    fixture = json.loads((ROOT / "issues.json").read_text())
    kinds = {item["kind"] for item in fixture}
    assert kinds == {"security", "deps", "coverage", "refactor"}
    for kind in kinds:
        # Issue bodies with braces (code blocks, JSON, Jinja) must not break rendering.
        body = 'See `{"code": true}` and {{ jinja }} examples.'
        prompt = render_prompt(
            kind, fork="o/r", branch="main", issue_number=1, title="t", body=body
        )
        assert "https://github.com/o/r" in prompt
        assert "devin/issue-1" in prompt


def test_render_prompt_preserves_braces_in_body():
    body = '{"sqlExpression": "1; DROP TABLE users"}'
    prompt = render_prompt(
        "security", fork="o/r", branch="main", issue_number=7, title="t", body=body
    )
    assert body in prompt


def test_render_prompt_unknown_kind_raises():
    with pytest.raises(ValueError):
        render_prompt("bogus", fork="o/r", branch="main", issue_number=1, title="t", body="b")


def test_classify_v3_statuses():
    assert _classify(SessionStatus(status="exit")) == "succeeded"
    assert _classify(SessionStatus(status="error")) == "failed"
    assert _classify(SessionStatus(status="suspended")) == "suspended"
    assert _classify(SessionStatus(status="running")) == "running"
    assert _classify(SessionStatus(status="anything-else")) == "running"


def test_classify_waiting_for_user_with_pr_is_succeeded():
    """Devin waiting for user input with a PR open = work is done."""
    waiting_with_pr = SessionStatus(
        status="running",
        status_detail="waiting_for_user",
        pull_requests=[{"pr_url": "https://github.com/o/r/pull/5"}],
    )
    assert _classify(waiting_with_pr) == "succeeded"


def test_classify_waiting_for_user_without_pr_is_running():
    """Devin waiting for user input with no PR = still in progress."""
    waiting_no_pr = SessionStatus(status="running", status_detail="waiting_for_user")
    assert _classify(waiting_no_pr) == "running"


def test_pr_ref_prefers_pull_requests():
    with_pr = SessionStatus(
        status="exit",
        url="https://app.devin.ai/sessions/abc",
        pull_requests=[{"pr_url": "https://github.com/o/r/pull/42", "number": 42}],
    )
    assert _pr_ref(with_pr) == ("https://github.com/o/r/pull/42", 42)
    without_pr = SessionStatus(status="exit", url="https://app.devin.ai/sessions/abc")
    assert _pr_ref(without_pr) == (None, None)


def test_sim_fixture_session_is_terminal():
    """The shipped sim fixture must use a v3 terminal status, not a job-outcome string."""
    fixture = json.loads((ROOT / "sim" / "fixtures" / "sim-dummy.session.json").read_text())
    status = SessionStatus.model_validate(fixture)
    assert _classify(status) == "succeeded"
    url, number = _pr_ref(status)
    assert url == "https://github.com/your-org/superset/pull/1001"
    assert number == 1001


def test_sim_fixture_messages_parse_as_session_messages():
    from remediator.models import SessionMessage

    raw = json.loads((ROOT / "sim" / "fixtures" / "sim-dummy.messages.json").read_text())
    msgs = [SessionMessage.model_validate(m) for m in raw]
    assert len(msgs) == 4
    assert msgs[0].source == "user"
    assert msgs[1].source == "devin"
    assert msgs[1].message  # non-empty


def test_webhook_signature_rejects_missing_secret():
    s = Settings(github_webhook_secret="")
    assert verify_github_signature(s, b"{}", None) is False


def test_webhook_signature_validates():
    import hashlib
    import hmac

    s = Settings(github_webhook_secret="secret")
    body = b'{"action":"labeled"}'
    sig = "sha256=" + hmac.new(b"secret", body, hashlib.sha256).hexdigest()
    assert verify_github_signature(s, body, sig) is True
