"""Optional Render API lookups that add details to an event.

Only used when RENDER_API_KEY is set. A failed lookup is logged and ignored.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from typing import Any

import httpx

log = logging.getLogger(__name__)

API = "https://api.render.com/v1"

# Resource ID prefix → API collection that has a `dashboardUrl` field.
_COLLECTIONS = {
    "srv-": "services",
    "crn-": "services",
    "dpg-": "postgres",
    "red-": "key-value",
}


class Enricher:
    def __init__(self, api_key: str, client: httpx.Client | None = None):
        self._client = client or httpx.Client(
            base_url=API,
            headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
            timeout=5.0,
        )
        self._dashboard_url = lru_cache(maxsize=512)(self._lookup_dashboard_url)

    def _get(self, path: str) -> dict[str, Any] | None:
        try:
            resp = self._client.get(path)
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, dict) else None
        except (httpx.HTTPError, ValueError) as e:
            log.warning("Render API %s failed: %s", path, e)
            return None

    def _lookup_dashboard_url(self, resource_id: str) -> str:
        collection = next((c for p, c in _COLLECTIONS.items() if resource_id.startswith(p)), None)
        if not collection:
            return ""
        data = self._get(f"/{collection}/{resource_id}") or {}
        return data.get("dashboardUrl", "") or ""

    def enrich(self, ctx: dict[str, Any]) -> dict[str, Any]:
        ctx = dict(ctx)
        if ctx.get("event_id"):
            event = self._get(f"/events/{ctx['event_id']}") or {}
            if isinstance(event.get("details"), dict):
                ctx["details"] = event["details"]
        if ctx.get("service_id"):
            # Keep the built-in URL if the API lookup fails.
            ctx["dashboard_url"] = self._dashboard_url(ctx["service_id"]) or ctx.get("dashboard_url", "")
        return ctx
