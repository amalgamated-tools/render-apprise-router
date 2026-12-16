"""Apprise targets: load them from config and send routed messages."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import apprise

from .rules import Route

log = logging.getLogger(__name__)

_NOTIFY_TYPES = {
    "info": apprise.NotifyType.INFO,
    "success": apprise.NotifyType.SUCCESS,
    "warning": apprise.NotifyType.WARNING,
    "failure": apprise.NotifyType.FAILURE,
}


class AppriseLoadError(Exception):
    pass


def text_config_from_env(value: str) -> str:
    """Turn APPRISE_URLS into Apprise TEXT config.

    Entries are separated by whitespace or newlines. Each entry is
    `tag=url` or `tag1,tag2=url` (a bare URL has no tags).
    """
    lines = []
    for token in value.split():
        scheme_at = token.find("://")
        eq_at = token.find("=")
        if scheme_at == -1:
            raise AppriseLoadError(f"APPRISE_URLS entry {token[:20]!r}... is not a URL")
        if 0 < eq_at < scheme_at:
            tags, url = token[:eq_at], token[eq_at + 1 :]
            lines.append(f"{tags}={url}")
        else:
            lines.append(token)
    return "\n".join(lines)


@dataclass
class Target:
    url: str  # privacy-masked, safe to print
    tags: frozenset[str]
    plugin: object = field(repr=False)


@dataclass
class Notifier:
    targets: list[Target]
    dry_run: bool = False

    @classmethod
    def load(cls, *, config_path: str | None = None, urls: str | None = None, dry_run: bool = False) -> "Notifier":
        if not config_path and not urls:
            raise AppriseLoadError("no Apprise targets: set APPRISE_CONFIG_PATH or APPRISE_URLS")

        cfg = apprise.AppriseConfig()
        # Apprise logs bad URLs as warnings and skips them; treat any as fatal.
        with apprise.LogCapture(level=logging.WARNING) as captured:
            if config_path:
                try:
                    with open(config_path, encoding="utf-8") as fh:
                        content = fh.read()
                except OSError as e:
                    raise AppriseLoadError(f"cannot read APPRISE_CONFIG_PATH: {e}") from e
                fmt = "yaml" if config_path.endswith((".yml", ".yaml")) else None
                if not cfg.add_config(content, format=fmt):
                    raise AppriseLoadError(f"Apprise could not parse {config_path}")
            else:
                if not cfg.add_config(text_config_from_env(urls or ""), format="text"):
                    raise AppriseLoadError("Apprise could not parse APPRISE_URLS")
            # Apprise 2.x renamed servers() to services().
            servers = (cfg.services if hasattr(cfg, "services") else cfg.servers)()
        problems = [line for line in captured.getvalue().splitlines() if line.strip()]
        if problems:
            raise AppriseLoadError("Apprise config problems:\n  " + "\n  ".join(problems))
        if not servers:
            raise AppriseLoadError("Apprise config contains no notification URLs")

        targets = [
            Target(url=s.url(privacy=True).split("?", 1)[0], tags=frozenset(str(t) for t in (s.tags or ())), plugin=s) for s in servers
        ]
        return cls(targets=targets, dry_run=dry_run)

    def tags(self) -> set[str]:
        return {t for target in self.targets for t in target.tags}

    def targets_for(self, tags: list[str]) -> list[Target]:
        wanted = set(tags)
        return [t for t in self.targets if t.tags & wanted]

    def send(self, routes: list[Route]) -> list[dict]:
        """Send each route. A target gets at most one message per event.

        Returns one result per route; never raises.
        """
        results = []
        notified: set[int] = set()
        for route in routes:
            targets = [t for t in self.targets_for(route.tags) if id(t) not in notified]
            notified.update(id(t) for t in targets)
            result = {"rule": route.rule, "tags": route.tags, "targets": [t.url for t in targets]}
            if not targets:
                result["ok"] = True
                result["skipped"] = "no new targets"
            elif self.dry_run:
                result["ok"] = True
                result["skipped"] = "dry run"
            else:
                ap = apprise.Apprise()
                for t in targets:
                    ap.add(t.plugin)
                try:
                    # Capture Apprise's warnings so a failed send says why (e.g. HTTP 429).
                    with apprise.LogCapture(level=logging.WARNING) as captured:
                        result["ok"] = bool(
                            ap.notify(
                                body=route.body or route.title,
                                title=route.title,
                                notify_type=_NOTIFY_TYPES[route.notify_type],
                            )
                        )
                    if not result["ok"]:
                        problems = [line.strip() for line in captured.getvalue().splitlines() if line.strip()]
                        result["error"] = "; ".join(problems) or "Apprise reported a failed send"
                except Exception as e:  # a broken target must not break the others
                    log.exception("apprise notify failed for rule %s", route.rule)
                    result["ok"] = False
                    result["error"] = str(e)
            results.append(result)
        return results
