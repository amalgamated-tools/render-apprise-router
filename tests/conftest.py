import base64
import json
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from standardwebhooks.webhooks import Webhook

SECRET = "whsec_" + base64.b64encode(b"test-secret-key-0123456789abcdef").decode()


def signed(payload: dict, *, msg_id: str = "evt-1", when: datetime | None = None, secret: str = SECRET):
    body = json.dumps(payload)
    when = when or datetime.now(timezone.utc)
    sig = Webhook(secret).sign(msg_id, when, body)
    headers = {
        "webhook-id": msg_id,
        "webhook-timestamp": str(int(when.timestamp())),
        "webhook-signature": sig,
        "content-type": "application/json",
    }
    return body, headers


def event(type_="deploy_ended", status="failed", service="prod-api", event_id="evt-1"):
    data = {"id": event_id, "serviceId": "srv-abc", "serviceName": service}
    if status:
        data["status"] = status
    return {"type": type_, "timestamp": "2026-12-16T10:00:00Z", "data": data}


class Catcher:
    """A local HTTP server that records what Apprise's json:// plugin posts."""

    def __init__(self):
        self.received: list[tuple[str, dict]] = []
        self.status = 200
        catcher = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("content-length", 0))
                catcher.received.append((self.path, json.loads(self.rfile.read(length) or b"{}")))
                self.send_response(catcher.status)
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def url(self, path: str) -> str:
        return f"json://127.0.0.1:{self.port}/{path}"

    def paths(self) -> list[str]:
        return sorted(p for p, _ in self.received)


@pytest.fixture
def catcher():
    c = Catcher()
    yield c
    c.server.shutdown()
