import json
from pathlib import Path

from remediator.config import Settings
from remediator.prompts import render_prompt
from remediator.webhooks import verify_github_signature


def test_prompt_templates_render_for_each_kind():
    fixture = json.loads((Path(__file__).resolve().parent.parent / "issues.json").read_text())
    kinds = {item["kind"] for item in fixture}
    assert kinds == {"security", "deps", "coverage", "refactor"}
    for kind in kinds:
        prompt = render_prompt(kind, fork="o/r", branch="main", issue_number=1, title="t", body="b")
        assert "https://github.com/o/r" in prompt
        assert "devin/issue-1" in prompt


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
