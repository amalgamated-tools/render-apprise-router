# render-apprise-router

Receive [Render webhooks](https://render.com/docs/webhooks) and route them to any of the 100+ notification services [Apprise](https://github.com/caronc/apprise) supports (Slack, Discord, ntfy, Teams, email, Pushover, …), using rules in a YAML file.

- **Config files, not a UI.** Rules live in `routing.yml` (in git, reviewed in PRs). Notification URLs, which contain secrets, live in an Apprise config or an environment variable.
- **Checked at startup.** Bad config stops the process with a readable error, so Render keeps your last good deploy running. The same check runs from the CLI and in CI.
- **Safe with Render's delivery rules.** It verifies signatures (Standard Webhooks), replies within the 15-second limit and sends in the background, and ignores Render's retries of an event it has already handled.

## How it works

```
Render ──webhook──▶ /webhooks/render ──verify──▶ routing.yml rules ──tags──▶ Apprise URLs
```

1. Each rule matches events by `type`, `service` (name), `service_id` and `status`, using glob patterns.
2. A matching rule sends to one or more **tags**.
3. Each Apprise URL has tags, and a URL receives a message when it has a tag the rule sends to.

Every matching rule fires, in order, until a rule with `stop: true`. Each tag and each URL gets at most one message per event.

## Quick start

### Deploy to Render

Click the button below, or create a Blueprint from your fork of this repo. Render asks for:

| Variable | Required | What it is |
|---|---|---|
| `RENDER_WEBHOOK_SECRET` | yes | The signing secret from the webhook's settings page (starts with `whsec_`). |
| `APPRISE_URLS` | yes, or `APPRISE_CONFIG_PATH` | Targets as `tag=url` entries separated by spaces or newlines. Use `tag1,tag2=url` for several tags. |
| `RENDER_API_KEY` | no | Adds event details and dashboard links to messages. |
| `ROUTER_ADMIN_TOKEN` | no | Turns on `/admin/config` and `/admin/simulate`. |

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/amalgamated-tools/render-apprise-router)

Then, in the Render Dashboard:

1. Go to your workspace's **Settings → Webhooks** and create a webhook.
2. Set its URL to `https://<your-service>.onrender.com/webhooks/render` and choose the events you want.
3. Copy its signing secret into `RENDER_WEBHOOK_SECRET`.

Webhooks need a Pro workspace or higher.

### Run it with Docker

```sh
docker run -p 10000:10000 \
  -e RENDER_WEBHOOK_SECRET=whsec_... \
  -e APPRISE_URLS="alerts=ntfy://ntfy.sh/my-topic" \
  ghcr.io/amalgamated-tools/render-apprise-router
```

### Run it with pip

```sh
pip install render-apprise-router
render-apprise-router serve
```

## Configuration

All configuration comes from environment variables and files.

| Variable | Default | Purpose |
|---|---|---|
| `ROUTING_PATH` | – | Path to a routing YAML file. |
| `ROUTING_YAML` | – | The routing YAML inline (used if `ROUTING_PATH` is unset). |
| *(neither set)* | built-in | [Built-in rules](render_apprise_router/default_routing.yml) send failures and outages to the `alerts` tag. |
| `APPRISE_CONFIG_PATH` | – | An [Apprise config file](https://github.com/caronc/apprise/wiki/config) (YAML or text). On Render, add it as a secret file and use `/etc/secrets/<name>`. |
| `APPRISE_URLS` | – | Used if `APPRISE_CONFIG_PATH` is unset. |
| `ROUTER_DRY_RUN` | off | `1` logs what would be sent and sends nothing. |
| `LOG_LEVEL` | `INFO` | |
| `PORT` | `10000` | |

### routing.yml

```yaml
# yaml-language-server: $schema=https://raw.githubusercontent.com/amalgamated-tools/render-apprise-router/main/schema/routing.schema.json
defaults:
  title: "{icon} {service_name}: {summary}"
  notify_type: info            # info | success | warning | failure

rules:
  - name: deploy-failed
    match: { type: [build_ended, deploy_ended], status: failed }
    tags: [oncall, deploys]
    notify_type: failure

  - name: database
    match: { type: "postgres_*_failed" }
    tags: [oncall, db]
    notify_type: failure
    stop: true                 # don't evaluate later rules for these events

  - name: prod-deploys
    match: { type: deploy_ended, status: succeeded, service: "prod-*" }
    tags: [deploys]
    notify_type: success
```

- `match` fields accept one glob or a list of globs. A field that is left out matches anything, and a rule without `match` matches every event.
- `title` and `body` are templates that can use these placeholders:

  | Placeholder | Needs `RENDER_API_KEY` |
  |---|---|
  | `{type}`, `{status}`, `{service_name}`, `{service_id}`, `{event_id}`, `{timestamp}` (as Render sent them) | no |
  | `{summary}`: a short phrase such as `deploy failed` | no |
  | `{icon}`: ❌ for failures, ✅ for successes, ⚠️ for cancellations, ℹ️ otherwise | no |
  | `{time}`: the timestamp as `2026-12-16 01:15 UTC` | no |
  | `{dashboard_url}`: a link to the resource in the Render dashboard | no, but exact only with it* |
  | `{details[...]}` (e.g. `{details[fromInstances]}`) | yes |

  A missing value renders as an empty string. The default title is `{icon} {service_name}: {summary}`.

  \* Without `RENDER_API_KEY`, service links use the web service path. That's right for web services, cron jobs, Postgres and Key Value, but the webhook doesn't say whether a `srv-` ID is a worker, private service or static site.

  A failed build or pre-deploy step also sends a failed `deploy_ended`, so matching only `deploy_ended` gives one message per failed deploy.

See [`examples/`](examples) for a full routing file and an Apprise config. [`schema/routing.schema.json`](schema/routing.schema.json) gives editors autocomplete and inline errors.

The event types are listed in [Render's webhook docs](https://render.com/docs/webhooks#supported-event-types). `status` is set only for `build_ended`, `deploy_ended`, `pre_deploy_ended`, `cron_job_run_ended` and `job_run_ended`.

## Checking your configuration

The server runs these checks at startup, and so does `render-apprise-router validate`:

- unknown or misspelled keys, and bad `notify_type` values
- template placeholders that don't exist
- rule tags that no Apprise URL has
- Apprise URLs that Apprise can't parse
- a `RENDER_WEBHOOK_SECRET` that is missing or malformed (when serving)

```console
$ render-apprise-router validate
OK: 5 rules from examples/routing.yml, 2 targets from examples/apprise.yml
  rule deploy-failed: {'type': ['deploy_ended'], 'status': ['failed']} → ['alerts', 'deploys'] (failure)
  ...

$ render-apprise-router simulate --type deploy_ended --status failed --service prod-api
rule deploy-failed → tags ['alerts', 'deploys'] (failure)
  target ntfy://ntfy.sh/r...c/
  title: ❌ prod-api: deploy failed
  body:  Service: prod-api (srv-example)
         Time: 2026-01-01 00:00 UTC
         https://dashboard.render.com/web/srv-example

$ render-apprise-router send-test --tag alerts      # sends a real message
```

`simulate --send` really sends the simulated event.

On a running service you can do the same over HTTP when `ROUTER_ADMIN_TOKEN` is set:

```sh
curl -H "Authorization: Bearer $TOKEN" https://<service>/admin/config
curl -H "Authorization: Bearer $TOKEN" -H content-type:application/json \
  -d '{"type":"deploy_ended","status":"failed","service_name":"prod-api"}' \
  "https://<service>/admin/simulate"          # add ?send=true to deliver
```

To check routing changes in CI, run `validate` against your files. This repo's own [CI workflow](.github/workflows/ci.yml) is an example.

## Notes

- Deduplication of Render's retries is in memory, so a restart during Render's 33-hour retry window can produce a duplicate message.
- Run a single instance. With several instances, each one deduplicates on its own.
- To send through an existing [apprise-api](https://github.com/caronc/apprise-api) server, use an `apprise://` or `apprises://` URL as a target.

## Development

```sh
uv venv && uv pip install -e ".[dev]"
pytest
render-apprise-router schema -o schema/routing.schema.json   # after changing the rule models
```
