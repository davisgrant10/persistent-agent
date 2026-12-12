"""Operational safeguards: budgets, kill switch, audit log, and authorization gate.

Key rule (project instructions section 6/13): agents can NEVER change permissions, credentials or tool grants.
Only actors of kind 'human' or 'system' may perform PRIVILEGED actions.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .db import Database

PRIVILEGED_ACTIONS = {
    "grant_tool",
    "revoke_tool",
    "activate_agent",
    "approve_tool",
    "change_credentials",
    "deploy_production",
    "destructive_db",
    "financial_transaction",
    "change_budget",
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class EmergencyStop(RuntimeError):
    pass


class BudgetExceeded(RuntimeError):
    pass


class PermissionDenied(PermissionError):
    pass


class KillSwitch:
    """Process-wide emergency stop. Orchestrator checks it between every task and retry."""

    def __init__(self) -> None:
        self._ev = threading.Event()
        self.reason = ""

    def trip(self, reason: str = "manual") -> None:
        self.reason = reason
        self._ev.set()

    def reset(self) -> None:
        self.reason = ""
        self._ev.clear()

    @property
    def tripped(self) -> bool:
        return self._ev.is_set()

    def check(self) -> None:
        if self.tripped:
            raise EmergencyStop(f"Emergency stop active: {self.reason}")


@dataclass
class Budget:
    max_tokens: int
    max_usd: float
    max_tasks: int
    spent_tokens: int = 0
    spent_usd: float = 0.0
    tasks_run: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def charge(self, tokens: int = 0, usd: float = 0.0) -> None:
        with self._lock:
            self.spent_tokens += tokens
            self.spent_usd += usd
            if self.spent_tokens > self.max_tokens or self.spent_usd > self.max_usd:
                raise BudgetExceeded(
                    f"Budget exceeded: {self.spent_tokens}/{self.max_tokens} tokens, "
                    f"${self.spent_usd:.4f}/${self.max_usd:.2f}"
                )

    def start_task(self) -> None:
        with self._lock:
            self.tasks_run += 1
            if self.tasks_run > self.max_tasks:
                raise BudgetExceeded(f"Task limit exceeded ({self.max_tasks})")


class Governance:
    """Authorization gate + audit log. Every decision (allowed or denied) is recorded."""

    def __init__(self, db: Database, kill: KillSwitch | None = None):
        self.db = db
        self.kill = kill or KillSwitch()

    def audit(
        self,
        actor: str,
        action: str,
        target: str = "",
        allowed: bool = True,
        detail: dict | str = "",
    ) -> None:
        d = detail if isinstance(detail, str) else json.dumps(detail, default=str)
        self.db.execute(
            "INSERT INTO audit_log(ts,actor,action,target,allowed,detail) VALUES(?,?,?,?,?,?)",
            (now(), actor, action, target, int(allowed), d),
        )

    def authorize(self, actor: str, action: str, target: str = "") -> None:
        """actor format: 'human:<name>', 'system:<component>', or 'agent:<agent_id>'."""
        kind = actor.split(":", 1)[0]
        if action in PRIVILEGED_ACTIONS and kind not in ("human", "system"):
            self.audit(
                actor,
                action,
                target,
                False,
                "privileged action requires human/system actor",
            )
            raise PermissionDenied(
                f"{actor} may not perform privileged action '{action}'"
            )
        self.audit(actor, action, target, True)

    def recent(self, limit: int = 50) -> list[dict]:
        return [
            dict(r)
            for r in self.db.query(
                "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)
            )
        ]
