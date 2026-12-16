from datetime import datetime, timedelta, timezone

import pytest

from render_apprise_router.dedupe import SeenIDs
from render_apprise_router.verify import Verifier, WebhookVerificationError
from conftest import SECRET, event, signed


def test_valid_signature_returns_payload():
    body, headers = signed(event())
    assert Verifier(SECRET).verify(body.encode(), headers)["type"] == "deploy_ended"


def test_tampered_body_rejected():
    body, headers = signed(event())
    with pytest.raises(WebhookVerificationError):
        Verifier(SECRET).verify(body.replace("failed", "succeeded").encode(), headers)


def test_stale_timestamp_rejected():
    body, headers = signed(event(), when=datetime.now(timezone.utc) - timedelta(minutes=10))
    with pytest.raises(WebhookVerificationError):
        Verifier(SECRET).verify(body.encode(), headers)


def test_wrong_secret_and_missing_headers_rejected():
    body, headers = signed(event(), secret="whsec_" + "b3RoZXItc2VjcmV0LWtleS0wMTIzNDU2Nzg5")
    with pytest.raises(WebhookVerificationError):
        Verifier(SECRET).verify(body.encode(), headers)
    with pytest.raises(WebhookVerificationError):
        Verifier(SECRET).verify(body.encode(), {})


def test_seen_ids_ttl_and_size():
    now = [0.0]
    seen = SeenIDs(ttl_seconds=10, max_size=2, clock=lambda: now[0])
    assert seen.check_and_add("a") is False
    assert seen.check_and_add("a") is True
    now[0] = 11
    assert seen.check_and_add("a") is False  # expired
    seen.check_and_add("b")
    seen.check_and_add("c")  # evicts oldest ("a")
    assert seen.check_and_add("a") is False
