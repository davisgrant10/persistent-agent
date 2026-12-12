"""FastAPI control plane. Read-mostly in Phase 1; privileged actions need a human API token (ENTERPRISE_ADMIN_TOKEN)."""

from __future__ import annotations

import os
import secrets

from fastapi import Depends, FastAPI, Header, HTTPException

from .master import Enterprise, MissingCredentials
from .seed import bootstrap


def create_app(ent: Enterprise | None = None) -> FastAPI:
    ent = ent or Enterprise()
    bootstrap(ent)
    app = FastAPI(title="LangSmith Deep Agent Enterprise", version="0.1.0")

    def admin(x_admin_token: str = Header(default="")) -> str:
        expected = os.getenv("ENTERPRISE_ADMIN_TOKEN", "")
        if not expected or not secrets.compare_digest(x_admin_token, expected):
            raise HTTPException(
                403, "admin token required (set ENTERPRISE_ADMIN_TOKEN)"
            )
        return "human:admin"

    @app.get("/health")
    def health():
        return {
            "status": "ok",
            "kill_switch": ent.kill.tripped,
            "credentials": ent.settings.credential_report(),
        }

    @app.get("/agents")
    def agents():
        return [
            a.model_dump(
                include={
                    "agent_id",
                    "name",
                    "department",
                    "supervisor",
                    "status",
                    "capabilities",
                    "tools",
                }
            )
            for a in ent.agent_registry.all()
        ]

    @app.get("/tools")
    def tools():
        return [
            t.model_dump(include={"tool_id", "kind", "risk", "status", "metrics"})
            for t in ent.tool_registry.all()
        ]

    @app.get("/audit")
    def audit(limit: int = 50, _: str = Depends(admin)):
        return ent.gov.recent(limit)

    @app.get("/metrics")
    def metrics():
        return ent.telemetry.summary()

    @app.post("/emergency-stop")
    def stop(reason: str = "manual", actor: str = Depends(admin)):
        ent.kill.trip(reason)
        ent.gov.audit(actor, "emergency_stop", "", True, reason)
        return {"stopped": True}

    @app.post("/emergency-stop/reset")
    def reset(actor: str = Depends(admin)):
        ent.kill.reset()
        ent.gov.audit(actor, "emergency_reset")
        return {"stopped": False}

    @app.post("/objectives")
    def objective(text: str, actor: str = Depends(admin)):
        try:
            r = ent.orchestrator().run(text)
        except MissingCredentials as e:
            raise HTTPException(503, str(e)) from e
        return r.__dict__

    return app
