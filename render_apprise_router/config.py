"""Load and check all configuration. Used by the server at startup and by the CLI."""

from __future__ import annotations

import os
from dataclasses import dataclass
from importlib import resources
from typing import Mapping

import yaml
from pydantic import ValidationError

from .notify import AppriseLoadError, Notifier
from .rules import Routing


class ConfigError(Exception):
    """Configuration is invalid. The message is meant for humans."""


@dataclass
class Config:
    routing: Routing
    routing_source: str
    notifier: Notifier
    apprise_source: str
    webhook_secret: str | None
    render_api_key: str | None
    admin_token: str | None
    dry_run: bool


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def _format_validation_error(e: ValidationError) -> str:
    lines = []
    for err in e.errors():
        loc = ".".join(str(p) for p in err["loc"]) or "(root)"
        msg = err["msg"]
        if err["type"] == "extra_forbidden":
            msg = "unknown key"
        lines.append(f"  {loc}: {msg}")
    return "\n".join(lines)


def parse_routing(text: str, source: str) -> Routing:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise ConfigError(f"routing config ({source}) is not valid YAML:\n  {e}") from e
    if not isinstance(data, dict):
        raise ConfigError(f"routing config ({source}) must be a YAML mapping with a 'rules' list")
    try:
        return Routing.model_validate(data)
    except ValidationError as e:
        raise ConfigError(f"routing config ({source}) is invalid:\n{_format_validation_error(e)}") from e


def load_routing(env: Mapping[str, str]) -> tuple[Routing, str]:
    if path := env.get("ROUTING_PATH"):
        try:
            with open(path, encoding="utf-8") as fh:
                return parse_routing(fh.read(), path), path
        except OSError as e:
            raise ConfigError(f"cannot read ROUTING_PATH: {e}") from e
    if inline := env.get("ROUTING_YAML"):
        return parse_routing(inline, "ROUTING_YAML"), "ROUTING_YAML"
    text = resources.files(__package__).joinpath("default_routing.yml").read_text(encoding="utf-8")
    return parse_routing(text, "built-in default"), "built-in default"


def load_config(env: Mapping[str, str] | None = None, *, require_secret: bool = False) -> Config:
    """Load everything and cross-check it. Raises ConfigError on any problem."""
    env = os.environ if env is None else env
    routing, routing_source = load_routing(env)

    config_path = env.get("APPRISE_CONFIG_PATH") or None
    urls = env.get("APPRISE_URLS") or None
    dry_run = _truthy(env.get("ROUTER_DRY_RUN"))
    try:
        notifier = Notifier.load(config_path=config_path, urls=urls, dry_run=dry_run)
    except AppriseLoadError as e:
        raise ConfigError(str(e)) from e
    apprise_source = config_path or "APPRISE_URLS"

    missing = sorted(routing.referenced_tags() - notifier.tags())
    if missing:
        raise ConfigError(
            f"routing rules use tag(s) {missing} that no Apprise URL has "
            f"(tags in {apprise_source}: {sorted(notifier.tags()) or 'none'})"
        )

    secret = env.get("RENDER_WEBHOOK_SECRET") or None
    if require_secret and not secret:
        raise ConfigError("RENDER_WEBHOOK_SECRET is not set (copy it from the webhook's settings page)")
    if secret and not secret.startswith("whsec_"):
        raise ConfigError("RENDER_WEBHOOK_SECRET should start with 'whsec_'")

    return Config(
        routing=routing,
        routing_source=routing_source,
        notifier=notifier,
        apprise_source=apprise_source,
        webhook_secret=secret,
        render_api_key=env.get("RENDER_API_KEY") or None,
        admin_token=env.get("ROUTER_ADMIN_TOKEN") or None,
        dry_run=dry_run,
    )


def summary(cfg: Config) -> dict:
    """A printable view of the config, with secrets masked."""
    return {
        "routing_source": cfg.routing_source,
        "apprise_source": cfg.apprise_source,
        "dry_run": cfg.dry_run,
        "enrichment": bool(cfg.render_api_key),
        "admin_api": bool(cfg.admin_token),
        "rules": [
            {
                "name": r.name,
                "match": r.match.model_dump(exclude_none=True),
                "tags": r.tags,
                "notify_type": (r.notify_type or cfg.routing.defaults.notify_type).value,
                "stop": r.stop,
            }
            for r in cfg.routing.rules
        ],
        "targets": [{"url": t.url, "tags": sorted(t.tags)} for t in cfg.notifier.targets],
    }
