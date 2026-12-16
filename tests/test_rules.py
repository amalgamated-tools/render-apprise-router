import pytest
from pydantic import ValidationError

from render_apprise_router.rules import Routing, event_context, render
from conftest import event

ROUTING = {
    "rules": [
        {"name": "deploy-failed", "match": {"type": "deploy_ended", "status": "failed"}, "tags": ["oncall", "deploys"], "notify_type": "failure"},
        {"name": "pg", "match": {"type": "postgres_*_failed"}, "tags": ["db"]},
        {"name": "prod", "match": {"service": ["prod-*", "api"]}, "tags": ["deploys", "prod"]},
        {"name": "all", "tags": ["firehose"]},
    ]
}


def ctx(**kw):
    return event_context(event(**kw))


def test_all_matching_rules_fire_and_tags_dedupe():
    routes = Routing.model_validate(ROUTING).route(ctx())
    assert [(r.rule, r.tags) for r in routes] == [
        ("deploy-failed", ["oncall", "deploys"]),
        ("prod", ["prod"]),  # deploys already used
        ("all", ["firehose"]),
    ]
    assert routes[0].notify_type == "failure"
    assert routes[1].notify_type == "info"


def test_status_and_glob_must_match():
    r = Routing.model_validate(ROUTING)
    assert [x.rule for x in r.route(ctx(status="succeeded", service="staging"))] == ["all"]
    assert [x.rule for x in r.route(ctx(type_="postgres_backup_failed", status=None, service="db"))] == ["pg", "all"]
    assert [x.rule for x in r.route(ctx(status="succeeded", service="api"))] == ["prod", "all"]


def test_stop_ends_evaluation():
    data = {"rules": [{"match": {"type": "deploy_*"}, "tags": ["a"], "stop": True}, {"tags": ["b"]}]}
    r = Routing.model_validate(data)
    assert [x.tags for x in r.route(ctx())] == [["a"]]
    assert [x.tags for x in r.route(ctx(type_="server_failed"))] == [["b"]]
    assert r.rules[0].name == "rule[0]"


def test_templates_render_and_blank_missing_values():
    r = Routing.model_validate(
        {"rules": [{"tags": ["x"], "title": "{service_name}: {type} {status}", "body": "a {details[fromInstances]} b\n{dashboard_url}"}]}
    )
    route = r.route(ctx(status=None) | {"dashboard_url": ""})[0]
    assert route.title == "prod-api: deploy_ended"
    assert route.body == "a b"
    c = ctx() | {"details": {"fromInstances": 2}, "dashboard_url": "https://d/x"}
    assert r.route(c)[0].body == "a 2 b\nhttps://d/x"


@pytest.mark.parametrize(
    "bad, message",
    [
        ({"rules": [{"tags": ["x"], "title": "{nope}"}]}, "unknown placeholder"),
        ({"rules": [{"tags": ["x"], "title": "{}"}]}, "positional"),
        ({"rules": [{"tags": ["x"], "body": "{type"}]}, "bad template"),
        ({"rules": [{"tags": ["x"], "notify_type": "loud"}]}, "notify_type"),
        ({"rules": [{"tags": ["x"], "mtach": {}}]}, "mtach"),
        ({"rules": [{"tags": ["x"], "match": {"typ": "a"}}]}, "typ"),
        ({"rules": [{"tags": []}]}, "tags"),
        ({"rules": []}, "rules"),
    ],
)
def test_invalid_routing_is_rejected(bad, message):
    with pytest.raises(ValidationError) as e:
        Routing.model_validate(bad)
    assert message in str(e.value)


def test_render_never_raises():
    assert render("{type!z}", {"type": "x"}) == "{type!z}"


@pytest.mark.parametrize(
    "ts,want",
    [
        ("2026-12-16T01:15:08.740966607Z", "2026-12-16 01:15 UTC"),
        ("2026-12-16T01:15:07Z", "2026-12-16 01:15 UTC"),
        ("2026-12-15T20:15:07-05:00", "2026-12-16 01:15 UTC"),
        ("not a time", "not a time"),
    ],
)
def test_format_time(ts, want):
    from render_apprise_router.rules import format_time

    assert format_time(ts) == want


def test_default_message_is_readable():
    from render_apprise_router.rules import event_context

    c = event_context(
        {
            "type": "build_ended",
            "timestamp": "2026-12-16T01:15:08.740966607Z",
            "data": {"id": "evt-1", "serviceId": "srv-abc", "serviceName": "api", "status": "failed"},
        }
    )
    assert c["summary"] == "build failed"
    assert c["icon"] == "❌"
    assert c["time"] == "2026-12-16 01:15 UTC"
    assert c["dashboard_url"] == "https://dashboard.render.com/web/srv-abc"
    assert event_context({"type": "deploy_ended", "data": {"status": "succeeded"}})["icon"] == "✅"
    assert event_context({"type": "server_failed", "data": {}})["summary"] == "server failed"
    assert event_context({"type": "postgres_unavailable", "data": {"serviceId": "dpg-x"}})["dashboard_url"].endswith("/d/dpg-x")
