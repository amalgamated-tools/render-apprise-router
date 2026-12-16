"""Routing rules: the routing.yml schema, event matching and message rendering."""

from __future__ import annotations

import fnmatch
import re
import string
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# Fields every template can use. `details` holds the Render API event details
# (only filled when RENDER_API_KEY is set), e.g. {details[fromInstances]}.
TEMPLATE_FIELDS = frozenset(
    {
        "type",
        "timestamp",
        "event_id",
        "service_id",
        "service_name",
        "status",
        "dashboard_url",
        "details",
        "summary",
        "icon",
        "time",
    }
)

DEFAULT_TITLE = "{icon} {service_name}: {summary}"
DEFAULT_BODY = "Service: {service_name} ({service_id})\nTime: {time}\n{dashboard_url}"

# Dashboard paths by resource ID prefix, used when the Render API isn't available.
# srv- IDs cover web services, workers, private services and static sites, and the
# webhook doesn't say which; /web/ is right for web services. Set RENDER_API_KEY
# for exact links to every type.
_DASHBOARD_PATHS = {"srv-": "web", "crn-": "cron", "dpg-": "d", "red-": "r"}


class NotifyType(str, Enum):
    info = "info"
    success = "success"
    warning = "warning"
    failure = "failure"


Patterns = list[str] | None


def _as_list(value: Any) -> Any:
    if isinstance(value, str):
        return [value]
    return value


class Match(BaseModel):
    """Glob patterns (fnmatch). A field that is left out matches anything.

    A list means "any of these patterns".
    """

    model_config = ConfigDict(extra="forbid")

    type: Patterns = None
    service: Patterns = Field(default=None, description="Service name glob")
    service_id: Patterns = None
    status: Patterns = None

    @field_validator("type", "service", "service_id", "status", mode="before")
    @classmethod
    def _norm(cls, v: Any) -> Any:
        return _as_list(v)

    def matches(self, ctx: dict[str, Any]) -> bool:
        checks = {
            "type": ctx.get("type", ""),
            "service": ctx.get("service_name", ""),
            "service_id": ctx.get("service_id", ""),
            "status": ctx.get("status", ""),
        }
        for field, value in checks.items():
            patterns = getattr(self, field)
            if patterns is None:
                continue
            if not any(fnmatch.fnmatchcase(value or "", p) for p in patterns):
                return False
        return True


def template_fields(template: str) -> set[str]:
    """Return the root field names a str.format template uses."""
    roots = set()
    for _, field, _, _ in string.Formatter().parse(template):
        if field is None:
            continue
        if field == "" or field.isdigit():
            raise ValueError(f"positional placeholder '{{{field}}}' is not allowed; use a named field")
        roots.add(re.split(r"[.\[]", field, maxsplit=1)[0])
    return roots


def _check_template(value: str | None) -> str | None:
    if value is None:
        return value
    try:
        unknown = template_fields(value) - TEMPLATE_FIELDS
    except ValueError as e:  # malformed braces, positional fields
        raise ValueError(f"bad template {value!r}: {e}") from e
    if unknown:
        raise ValueError(
            f"template {value!r} uses unknown placeholder(s) {sorted(unknown)}; "
            f"allowed: {sorted(TEMPLATE_FIELDS)}"
        )
    return value


class Defaults(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = DEFAULT_TITLE
    body: str = DEFAULT_BODY
    notify_type: NotifyType = NotifyType.info

    @field_validator("title", "body")
    @classmethod
    def _tmpl(cls, v: str | None) -> str | None:
        return _check_template(v)


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    match: Match = Field(default_factory=Match)
    tags: list[str] = Field(min_length=1)
    title: str | None = None
    body: str | None = None
    notify_type: NotifyType | None = None
    stop: bool = Field(default=False, description="Stop evaluating later rules when this one matches")

    @field_validator("title", "body")
    @classmethod
    def _tmpl(cls, v: str | None) -> str | None:
        return _check_template(v)

    @field_validator("tags", mode="before")
    @classmethod
    def _tags(cls, v: Any) -> Any:
        return _as_list(v)


class Routing(BaseModel):
    model_config = ConfigDict(extra="forbid")

    defaults: Defaults = Field(default_factory=Defaults)
    rules: list[Rule] = Field(min_length=1)

    @model_validator(mode="after")
    def _name_rules(self) -> "Routing":
        for i, rule in enumerate(self.rules):
            if rule.name is None:
                rule.name = f"rule[{i}]"
        return self

    def referenced_tags(self) -> set[str]:
        return {t for r in self.rules for t in r.tags}

    def route(self, ctx: dict[str, Any]) -> list["Route"]:
        """Return the routes for an event, in rule order.

        Every matching rule fires until one with `stop: true`. A tag that an
        earlier rule already used is dropped from later rules.
        """
        routes: list[Route] = []
        used: set[str] = set()
        for rule in self.rules:
            if not rule.match.matches(ctx):
                continue
            tags = [t for t in rule.tags if t not in used]
            used.update(tags)
            if tags:
                routes.append(
                    Route(
                        rule=rule.name or "",
                        tags=tags,
                        title=render(rule.title or self.defaults.title, ctx),
                        body=render(rule.body or self.defaults.body, ctx),
                        notify_type=(rule.notify_type or self.defaults.notify_type).value,
                    )
                )
            if rule.stop:
                break
        return routes


class Route(BaseModel):
    rule: str
    tags: list[str]
    title: str
    body: str
    notify_type: str


class _Blank(dict):
    def __missing__(self, key: str) -> str:
        return ""


def render(template: str, ctx: dict[str, Any]) -> str:
    """Format a template. Missing values become empty strings."""
    values = _Blank({k: ("" if v is None else v) for k, v in ctx.items()})
    values.setdefault("details", _Blank())
    if isinstance(values["details"], dict) and not isinstance(values["details"], _Blank):
        values["details"] = _Blank(values["details"])
    try:
        text = string.Formatter().vformat(template, (), values)
    except (KeyError, IndexError, AttributeError, TypeError, ValueError):
        text = template
    # Collapse the gaps that empty fields leave behind.
    lines = [re.sub(r"[ \t]{2,}", " ", line).rstrip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line.strip()).strip()


def summarize(type_: str, status: str) -> str:
    """A short phrase for an event: build_ended + failed → "build failed"."""
    words = type_.removesuffix("_ended").replace("_", " ").strip()
    return f"{words} {status}".strip() if status else words


def icon_for(type_: str, status: str) -> str:
    state = (status or type_).lower()
    if "fail" in state or "unavailable" in state or "unhealthy" in state or "exhausted" in state:
        return "❌"
    if state in ("succeeded", "success", "live") or state.endswith("succeeded"):
        return "✅"
    if "cancel" in state or "stale" in state:
        return "⚠️"
    return "ℹ️"


def format_time(timestamp: str) -> str:
    """2026-12-16T01:15:08.740966607Z → 2026-12-16 01:15 UTC. Unparseable input is returned as is."""
    # Render sends up to nanoseconds; Python parses at most microseconds.
    trimmed = re.sub(r"(\.\d{6})\d+", r"\1", timestamp.strip()).replace("Z", "+00:00")
    try:
        when = datetime.fromisoformat(trimmed)
    except ValueError:
        return timestamp
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def dashboard_url_for(resource_id: str) -> str:
    path = next((p for prefix, p in _DASHBOARD_PATHS.items() if resource_id.startswith(prefix)), None)
    return f"https://dashboard.render.com/{path}/{resource_id}" if path else ""


def event_context(payload: dict[str, Any]) -> dict[str, Any]:
    """Flatten a Render webhook payload into the template/matching context."""
    data = payload.get("data") or {}
    type_ = payload.get("type", "") or ""
    status = data.get("status", "") or ""
    timestamp = payload.get("timestamp", "") or ""
    service_id = data.get("serviceId", "") or ""
    return {
        "type": type_,
        "timestamp": timestamp,
        "event_id": data.get("id", ""),
        "service_id": service_id,
        "service_name": data.get("serviceName", ""),
        "status": status,
        "dashboard_url": dashboard_url_for(service_id),
        "details": {},
        "summary": summarize(type_, status),
        "icon": icon_for(type_, status),
        "time": format_time(timestamp),
    }
