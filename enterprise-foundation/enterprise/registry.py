"""Centralized agent and tool registries, persisted as AGENT_REGISTRY.json / TOOL_REGISTRY.json (human-readable, git-diffable)."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

Status = Literal["draft", "approved", "active", "suspended", "retired"]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Limits(BaseModel):
    max_tokens: int = 50_000
    max_usd: float = 0.50
    max_retries: int = 2
    max_recursion: int = 25
    timeout_s: int = 120


class ToolSpec(BaseModel):
    tool_id: str
    name: str
    description: str
    kind: Literal["python", "rest_api", "mcp_server", "sql_readonly"] = "python"
    config: dict = Field(
        default_factory=dict
    )  # kind-specific (url, allowed_hosts, mcp command...)
    input_schema: dict = Field(default_factory=dict)
    output_schema: dict = Field(default_factory=dict)
    risk: Literal["low", "medium", "high"] = (
        "low"  # high = needs human approval for every grant
    )
    test_cases: list[dict] = Field(default_factory=list)
    status: Status = "draft"
    version: int = 1
    history: list[dict] = Field(default_factory=list)
    metrics: dict = Field(default_factory=dict)


class AgentSpec(BaseModel):
    agent_id: str
    name: str
    description: str
    department: str
    supervisor: str | None
    responsibilities: list[str]
    system_instructions: str
    model: str = "anthropic:claude-sonnet-5-5"
    tools: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    capabilities: list[str] = Field(
        default_factory=list
    )  # capability tags used by the orchestrator for routing
    memory_namespaces: list[str] = Field(default_factory=list)
    input_schema: dict = Field(
        default_factory=lambda: {
            "type": "object",
            "properties": {"task": {"type": "string"}},
        }
    )
    output_schema: dict = Field(
        default_factory=lambda: {
            "type": "object",
            "properties": {"result": {"type": "string"}},
        }
    )
    permissions: list[str] = Field(default_factory=list)
    limits: Limits = Field(default_factory=Limits)
    evaluation_criteria: list[str] = Field(default_factory=list)
    escalation: str = "Escalate to supervisor with a summary of what was tried."
    metrics: dict = Field(default_factory=dict)
    status: Status = "draft"
    version: int = 1
    history: list[dict] = Field(default_factory=list)
    evaluation: dict = Field(default_factory=dict)


class _JsonRegistry:
    model: type[BaseModel]
    id_field: str
    root_key: str

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._items: dict[str, BaseModel] = {}
        if self.path.exists():
            data = json.loads(self.path.read_text() or "{}")
            for raw in data.get(self.root_key, []):
                m = self.model.model_validate(raw)
                self._items[getattr(m, self.id_field)] = m

    def _save(self) -> None:
        with self._lock:
            payload = {
                "schema_version": 1,
                "updated_at": _now(),
                self.root_key: [m.model_dump() for m in self._items.values()],
            }
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, indent=2))
            tmp.replace(self.path)

    def get(self, item_id: str):
        return self._items.get(item_id)

    def all(self, status: str | None = None):
        return [m for m in self._items.values() if status is None or m.status == status]

    def upsert(self, item, note: str = "") -> None:
        with self._lock:
            old = self._items.get(getattr(item, self.id_field))
            if old is not None:
                item.version = old.version + 1
                item.history = old.history + [
                    {
                        "version": old.version,
                        "at": _now(),
                        "note": note,
                        "snapshot": old.model_dump(exclude={"history"}),
                    }
                ]
            self._items[getattr(item, self.id_field)] = item
            self._save()

    def set_status(self, item_id: str, status: Status, note: str = "") -> None:
        with self._lock:
            m = self._items[item_id]
            m.history.append(
                {"at": _now(), "note": f"status {m.status} -> {status}. {note}"}
            )
            m.status = status
            self._save()


class ToolRegistry(_JsonRegistry):
    model, id_field, root_key = ToolSpec, "tool_id", "tools"


class AgentRegistry(_JsonRegistry):
    model, id_field, root_key = AgentSpec, "agent_id", "agents"

    def children(self, agent_id: str) -> list[AgentSpec]:
        return [a for a in self._items.values() if a.supervisor == agent_id]

    def with_capability(
        self, capability: str, active_only: bool = True
    ) -> list[AgentSpec]:
        return [
            a
            for a in self._items.values()
            if capability in a.capabilities
            and (a.status == "active" or not active_only)
        ]
