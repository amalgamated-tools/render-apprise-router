"""Render webhook signatures (Standard Webhooks spec)."""

from __future__ import annotations

from typing import Mapping

from standardwebhooks.webhooks import Webhook, WebhookVerificationError

__all__ = ["Verifier", "WebhookVerificationError"]


class Verifier:
    def __init__(self, secret: str):
        self._wh = Webhook(secret)

    def verify(self, body: bytes, headers: Mapping[str, str]) -> dict:
        """Check the signature and timestamp (5 minute tolerance) and return the parsed payload.

        Raises WebhookVerificationError if anything is wrong.
        """
        wanted = {k: headers.get(k, "") for k in ("webhook-id", "webhook-timestamp", "webhook-signature")}
        payload = self._wh.verify(body, wanted)
        if not isinstance(payload, dict):
            raise WebhookVerificationError("payload is not a JSON object")
        return payload
