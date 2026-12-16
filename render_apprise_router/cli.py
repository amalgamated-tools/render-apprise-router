"""Command line: validate config, simulate events, send tests, run the server."""

from __future__ import annotations

import argparse
import json
import os
import sys

from .config import ConfigError, load_config, summary
from .main import SimulateRequest, process_event
from .rules import Route, Routing


def _load(require_secret: bool = False):
    try:
        return load_config(require_secret=require_secret)
    except ConfigError as e:
        print(f"config error: {e}", file=sys.stderr)
        sys.exit(1)


def cmd_validate(args: argparse.Namespace) -> int:
    cfg = _load(require_secret=args.require_secret)
    s = summary(cfg)
    print(f"OK: {len(s['rules'])} rules from {s['routing_source']}, {len(s['targets'])} targets from {s['apprise_source']}")
    if args.verbose:
        print(json.dumps(s, indent=2))
    else:
        for r in s["rules"]:
            print(f"  rule {r['name']}: {r['match'] or 'any event'} → {r['tags']} ({r['notify_type']}){' stop' if r['stop'] else ''}")
        for t in s["targets"]:
            print(f"  target {t['url']} tags={t['tags']}")
    return 0


def cmd_simulate(args: argparse.Namespace) -> int:
    cfg = _load()
    req = SimulateRequest(
        type=args.type,
        status=args.status,
        service_name=args.service,
        service_id=args.service_id,
    )
    result = process_event(cfg, None, req.payload(), send=args.send)
    if not result["routes"]:
        print("no rule matched; nothing would be sent")
        return 0
    for route in result["routes"]:
        targets = cfg.notifier.targets_for(route["tags"])
        print(f"rule {route['rule']} → tags {route['tags']} ({route['notify_type']})")
        for t in targets:
            print(f"  target {t.url}")
        print(f"  title: {route['title']}")
        print("  body:  " + route["body"].replace("\n", "\n         "))
    if args.send:
        failed = [r for r in result["results"] if not r.get("ok")]
        print(f"sent: {len(result['results']) - len(failed)} ok, {len(failed)} failed")
        return 1 if failed else 0
    return 0


def cmd_send_test(args: argparse.Namespace) -> int:
    cfg = _load()
    missing = set(args.tag) - cfg.notifier.tags()
    if missing:
        print(f"no Apprise URL has tag(s) {sorted(missing)}", file=sys.stderr)
        return 1
    route = Route(
        rule="send-test",
        tags=args.tag,
        title="render-apprise-router test",
        body=args.message,
        notify_type="info",
    )
    results = cfg.notifier.send([route])
    for r in results:
        print(f"{'ok' if r.get('ok') else 'FAILED'}: {r['targets']}")
    return 0 if all(r.get("ok") for r in results) else 1


def cmd_schema(args: argparse.Namespace) -> int:
    schema = Routing.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["title"] = "render-apprise-router routing config"
    text = json.dumps(schema, indent=2) + "\n"
    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(text)
    else:
        sys.stdout.write(text)
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    _load(require_secret=True)  # print a readable error before uvicorn starts
    import uvicorn

    uvicorn.run(
        "render_apprise_router.main:app",
        host=args.host,
        port=args.port,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="render-apprise-router", description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)

    v = sub.add_parser("validate", help="check routing and Apprise config")
    v.add_argument("--require-secret", action="store_true", help="also require RENDER_WEBHOOK_SECRET")
    v.add_argument("-v", "--verbose", action="store_true", help="print the full config as JSON")
    v.set_defaults(func=cmd_validate)

    s = sub.add_parser("simulate", help="show what an event would do")
    s.add_argument("--type", required=True, help="event type, e.g. deploy_ended")
    s.add_argument("--status", help="succeeded, failed or canceled")
    s.add_argument("--service", default="example-service", help="service name")
    s.add_argument("--service-id", default="srv-example")
    s.add_argument("--send", action="store_true", help="really send the notifications")
    s.set_defaults(func=cmd_simulate)

    t = sub.add_parser("send-test", help="send a test notification to tagged targets")
    t.add_argument("--tag", action="append", required=True, help="tag to send to (repeatable)")
    t.add_argument("--message", default="Test notification from render-apprise-router.")
    t.set_defaults(func=cmd_send_test)

    sc = sub.add_parser("schema", help="print the JSON Schema for routing.yml")
    sc.add_argument("-o", "--output", help="write to a file")
    sc.set_defaults(func=cmd_schema)

    sv = sub.add_parser("serve", help="run the HTTP server")
    sv.add_argument("--host", default="0.0.0.0")
    sv.add_argument("--port", type=int, default=int(os.environ.get("PORT", "10000")))
    sv.set_defaults(func=cmd_serve)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
