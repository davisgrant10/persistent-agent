"""Persistent, namespaced memory with provenance, confidence, access control and version history.

Unverified entries are stored but are NOT returned as organizational knowledge unless explicitly requested.
"""

from __future__ import annotations

from dataclasses import dataclass

from .db import Database
from .safeguards import PermissionDenied, now

NAMESPACES = {
    "enterprise",
    "department",
    "agent",
    "application",
    "user_preferences",
    "task_history",
    "research",
    "workflows_success",
    "workflows_failed",
    "error_resolutions",
    "decisions",
    "lessons",
}
# Namespaces any agent may read; others require scope match (e.g. agent:<id>, department:<name>, application:<name>)
PUBLIC_READ = {
    "enterprise",
    "lessons",
    "error_resolutions",
    "decisions",
    "workflows_success",
    "workflows_failed",
}


@dataclass
class Scope:
    """Who is asking. Determines which scoped namespaces are readable/writable."""

    actor: str  # e.g. 'agent:research_agent', 'human:grant', 'system:orchestrator'
    agent_id: str | None = None
    department: str | None = None
    applications: tuple[str, ...] = ()

    @property
    def privileged(self) -> bool:
        return self.actor.split(":", 1)[0] in ("human", "system")


def _split(ns: str) -> tuple[str, str]:
    base, _, sub = ns.partition(":")
    if base not in NAMESPACES:
        raise ValueError(
            f"Unknown memory namespace '{base}'. Valid: {sorted(NAMESPACES)}"
        )
    return base, sub


class MemoryStore:
    def __init__(self, db: Database):
        self.db = db

    def _can(self, scope: Scope, ns: str, write: bool) -> bool:
        base, sub = _split(ns)
        if scope.privileged:
            return True
        if write and base in ("enterprise", "decisions"):
            return False  # agents propose; humans/system promote
        if base in PUBLIC_READ:
            return True
        if base == "agent":
            return sub == scope.agent_id
        if base == "department":
            return sub == scope.department
        if base == "application":
            return sub in scope.applications
        if base in ("research", "task_history"):
            return True
        return False  # user_preferences only for privileged

    def write(
        self,
        scope: Scope,
        namespace: str,
        key: str,
        value: str,
        *,
        source: str,
        confidence: float = 0.5,
        verified: bool = False,
    ) -> int:
        if not self._can(scope, namespace, write=True):
            raise PermissionDenied(
                f"{scope.actor} cannot write to memory namespace '{namespace}'"
            )
        if verified and not scope.privileged:
            verified = False  # agents cannot self-verify
        if not source:
            raise ValueError("source attribution is required")
        if not 0.0 <= confidence <= 1.0:
            raise ValueError("confidence must be within [0,1]")
        prev = (
            self.db.query(
                "SELECT MAX(version) v FROM memory WHERE namespace=? AND key=?",
                (namespace, key),
            )[0]["v"]
            or 0
        )
        with self.db.tx() as c:
            c.execute(
                "UPDATE memory SET current=0 WHERE namespace=? AND key=?",
                (namespace, key),
            )
            cur = c.execute(
                "INSERT INTO memory(namespace,key,value,source,confidence,verified,version,created_by,created_at,current) "
                "VALUES(?,?,?,?,?,?,?,?,?,1)",
                (
                    namespace,
                    key,
                    value,
                    source,
                    confidence,
                    int(verified),
                    prev + 1,
                    scope.actor,
                    now(),
                ),
            )
            return cur.lastrowid

    def read(
        self, scope: Scope, namespace: str, key: str, include_unverified: bool = False
    ) -> dict | None:
        if not self._can(scope, namespace, write=False):
            raise PermissionDenied(
                f"{scope.actor} cannot read memory namespace '{namespace}'"
            )
        rows = self.db.query(
            "SELECT * FROM memory WHERE namespace=? AND key=? AND current=1",
            (namespace, key),
        )
        if not rows:
            return None
        r = dict(rows[0])
        if not r["verified"] and not include_unverified:
            return None
        return r

    def search(
        self,
        scope: Scope,
        text: str,
        namespaces: list[str] | None = None,
        include_unverified: bool = False,
        limit: int = 10,
    ) -> list[dict]:
        """Keyword search (Phase 1). Vector/semantic retrieval is a Phase 2 item."""
        like = f"%{text.lower()}%"
        rows = self.db.query(
            "SELECT * FROM memory WHERE current=1 AND (lower(value) LIKE ? OR lower(key) LIKE ?) "
            "ORDER BY confidence DESC, id DESC",
            (like, like),
        )
        out = []
        for r in rows:
            d = dict(r)
            if (
                namespaces
                and d["namespace"].split(":")[0] not in namespaces
                and d["namespace"] not in namespaces
            ):
                continue
            if not self._can(scope, d["namespace"], write=False):
                continue
            if not d["verified"] and not include_unverified:
                continue
            out.append(d)
            if len(out) >= limit:
                break
        return out

    def verify(self, scope: Scope, memory_id: int) -> None:
        if not scope.privileged:
            raise PermissionDenied("only human/system actors can verify memory")
        self.db.execute("UPDATE memory SET verified=1 WHERE id=?", (memory_id,))

    def history(self, namespace: str, key: str) -> list[dict]:
        return [
            dict(r)
            for r in self.db.query(
                "SELECT * FROM memory WHERE namespace=? AND key=? ORDER BY version",
                (namespace, key),
            )
        ]
