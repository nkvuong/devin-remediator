from __future__ import annotations

import hashlib
import hmac

from remediator.config import Settings


def verify_github_signature(settings: Settings, body: bytes, signature_header: str | None) -> bool:
    if not settings.github_webhook_secret:
        return False
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = hmac.new(
        settings.github_webhook_secret.encode(),
        body,
        hashlib.sha256,
    ).hexdigest()
    given = signature_header.removeprefix("sha256=")
    return hmac.compare_digest(expected, given)
