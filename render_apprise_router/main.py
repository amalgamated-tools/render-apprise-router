"""HTTP server: receives Render webhooks and routes them to Apprise."""

from __future__ import annotations

import hmac
import logging
import os
from contextlib import asynccontextmanager
from typing import Any

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import __version__
from .config import Config, load_config, summary
from .dedupe import SeenIDs
from .enrich import Enricher
from .rules import event_context
from .verify import Verifier, WebhookVerificationError

log = logging.getLogger("render_apprise_router")


def process_event(cfg: Config, enricher: Enricher | None, payload: dict[str, Any], *, send: bool = True) -> dict:
    """Enrich, match and (optionally) send one event. Never raises."""
    ctx = event_context(payload)
    try:
        if enricher:
            ctx = enricher.enrich(ctx)
        routes = cfg.routing.route(ctx)
        if not routes:
            log.info("event %s %s (%s): no rule matched", ctx["event_id"], ctx["type"], ctx["service_name"])
            return {"event": ctx, "routes": [], "results": []}
        results = cfg.notifier.send(routes) if send else []
        for r in results:
            level = logging.INFO if r.get("ok") else logging.ERROR
            log.log(level, "event %s %s → rule %s tags %s: %s", ctx["event_id"], ctx["type"], r["rule"], r["tags"], r)
        return {"event": ctx, "routes": [r.model_dump() for r in routes], "results": results}
    except Exception:
        log.exception("failed to process event %s", ctx.get("event_id"))
        return {"event": ctx, "routes": [], "results": [], "error": "processing failed"}


class SimulateRequest(BaseModel):
    type: str
    service_name: str = "example-service"
    service_id: str = "srv-example"
    status: str | None = None
    event_id: str = "evt-simulated"
    timestamp: str = "2026-01-01T00:00:00Z"

    def payload(self) -> dict:
        data = {"id": self.event_id, "serviceId": self.service_id, "serviceName": self.service_name}
        if self.status:
            data["status"] = self.status
        return {"type": self.type, "timestamp": self.timestamp, "data": data}


def create_app(cfg: Config | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Fail fast: a bad config stops the process, so Render keeps the old deploy.
        config = cfg or load_config(require_secret=True)
        app.state.cfg = config
        app.state.verifier = Verifier(config.webhook_secret)
        app.state.enricher = Enricher(config.render_api_key) if config.render_api_key else None
        app.state.seen = SeenIDs()
        log.info(
            "loaded %d rules from %s, %d targets from %s%s",
            len(config.routing.rules),
            config.routing_source,
            len(config.notifier.targets),
            config.apprise_source,
            " (dry run)" if config.dry_run else "",
        )
        yield

    app = FastAPI(title="render-apprise-router", version=__version__, lifespan=lifespan)

    @app.get("/healthz")
    def healthz(request: Request) -> dict:
        c: Config = request.app.state.cfg
        return {"ok": True, "rules": len(c.routing.rules), "targets": len(c.notifier.targets)}

    @app.post("/webhooks/render", status_code=202)
    async def render_webhook(request: Request, background: BackgroundTasks):
        body = await request.body()
        try:
            payload = request.app.state.verifier.verify(body, request.headers)
        except WebhookVerificationError as e:
            log.warning("rejected webhook: %s", e)
            raise HTTPException(status_code=401, detail="invalid signature")

        webhook_id = request.headers.get("webhook-id", "")
        if request.app.state.seen.check_and_add(webhook_id):
            log.info("duplicate webhook %s ignored", webhook_id)
            return JSONResponse({"accepted": True, "duplicate": True}, status_code=200)

        # Reply now; Render gives up after 15 s and Apprise targets can be slow.
        # A sync function runs in FastAPI's threadpool after the response is sent.
        background.add_task(process_event, request.app.state.cfg, request.app.state.enricher, payload)
        return {"accepted": True}

    def require_admin(request: Request, authorization: str = Header(default="")) -> None:
        token = request.app.state.cfg.admin_token
        if not token:
            raise HTTPException(status_code=404)
        given = authorization.removeprefix("Bearer ").strip()
        if not hmac.compare_digest(given.encode(), token.encode()):
            raise HTTPException(status_code=401, detail="bad admin token")

    @app.get("/admin/config", dependencies=[Depends(require_admin)])
    def admin_config(request: Request) -> dict:
        return summary(request.app.state.cfg)

    @app.post("/admin/simulate", dependencies=[Depends(require_admin)])
    def admin_simulate(request: Request, req: SimulateRequest, send: bool = False) -> dict:
        """Show what an event would do. With ?send=true, really send it."""
        return process_event(request.app.state.cfg, request.app.state.enricher, req.payload(), send=send)

    return app


def _configure_logging() -> None:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


_configure_logging()
app = create_app()
