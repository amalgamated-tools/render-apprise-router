import json

import pytest
from fastapi.testclient import TestClient

from render_apprise_router.config import load_config
from render_apprise_router.main import create_app
from conftest import SECRET, event, signed

ROUTING = """
rules:
  - name: deploy-failed
    match: {type: deploy_ended, status: failed}
    tags: [oncall, deploys]
    notify_type: failure
  - name: everything
    tags: [firehose]
"""


@pytest.fixture
def client(catcher):
    urls = " ".join(
        [
            "oncall=" + catcher.url("oncall"),
            "deploys,firehose=" + catcher.url("deploys"),  # shared target gets one message
            "firehose=" + catcher.url("firehose"),
        ]
    )
    env = {"APPRISE_URLS": urls, "ROUTING_YAML": ROUTING, "RENDER_WEBHOOK_SECRET": SECRET, "ROUTER_ADMIN_TOKEN": "t0ken"}
    with TestClient(create_app(load_config(env, require_secret=True))) as c:
        yield c


def post(client, payload, **kw):
    body, headers = signed(payload, **kw)
    return client.post("/webhooks/render", content=body, headers=headers)


def test_failed_deploy_routes_to_right_targets(client, catcher):
    r = post(client, event())
    assert r.status_code == 202
    assert catcher.paths() == ["/deploys", "/firehose", "/oncall"]
    by_path = dict(catcher.received)
    assert by_path["/oncall"]["title"] == "[prod-api] deploy_ended failed"
    assert by_path["/oncall"]["type"] == "failure"
    assert "srv-abc" in by_path["/oncall"]["message"]
    assert by_path["/firehose"]["type"] == "info"


def test_success_goes_to_catch_all_only(client, catcher):
    post(client, event(status="succeeded", event_id="evt-2"), msg_id="evt-2")
    assert catcher.paths() == ["/deploys", "/firehose"]  # both carry the firehose tag


def test_retry_is_deduplicated(client, catcher):
    post(client, event())
    r = post(client, event())
    assert r.status_code == 200 and r.json()["duplicate"] is True
    assert len(catcher.received) == 3


def test_bad_signature_is_401(client, catcher):
    body, headers = signed(event())
    r = client.post("/webhooks/render", content=body + " ", headers=headers)
    assert r.status_code == 401
    assert catcher.received == []


def test_healthz(client):
    assert client.get("/healthz").json() == {"ok": True, "rules": 2, "targets": 3}


def test_admin_requires_token(client):
    assert client.get("/admin/config").status_code == 401
    cfg = client.get("/admin/config", headers={"Authorization": "Bearer t0ken"}).json()
    assert [r["name"] for r in cfg["rules"]] == ["deploy-failed", "everything"]
    assert all("127.0.0.1" in t["url"] for t in cfg["targets"])


def test_admin_simulate_dry_and_send(client, catcher):
    h = {"Authorization": "Bearer t0ken"}
    r = client.post("/admin/simulate", json={"type": "deploy_ended", "status": "failed"}, headers=h).json()
    assert [x["rule"] for x in r["routes"]] == ["deploy-failed", "everything"]
    assert catcher.received == []
    client.post("/admin/simulate?send=true", json={"type": "server_failed"}, headers=h)
    assert catcher.paths() == ["/deploys", "/firehose"]


def test_admin_disabled_without_token(catcher):
    env = {"APPRISE_URLS": "firehose=" + catcher.url("f"), "ROUTING_YAML": "rules: [{tags: [firehose]}]", "RENDER_WEBHOOK_SECRET": SECRET}
    with TestClient(create_app(load_config(env))) as c:
        assert c.get("/admin/config").status_code == 404


def test_dry_run_sends_nothing(catcher):
    env = {"APPRISE_URLS": "firehose=" + catcher.url("f"), "ROUTING_YAML": "rules: [{tags: [firehose]}]",
           "RENDER_WEBHOOK_SECRET": SECRET, "ROUTER_DRY_RUN": "1"}
    with TestClient(create_app(load_config(env))) as c:
        assert post(c, event()).status_code == 202
    assert catcher.received == []


def test_failed_send_reports_reason(catcher):
    from render_apprise_router.notify import Notifier
    from render_apprise_router.rules import Route

    catcher.status = 429
    n = Notifier.load(urls=f"alerts={catcher.url('a')}")
    [result] = n.send([Route(rule="r", tags=["alerts"], title="t", body="b", notify_type="failure")])
    assert result["ok"] is False
    assert "429" in result["error"]
