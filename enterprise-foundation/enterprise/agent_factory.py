"""Agent Factory: create DRAFT agents, run functional/security/performance gates, activate only on pass (by human/system)."""

from __future__ import annotations

from collections.abc import Callable

from .registry import AgentRegistry, AgentSpec, ToolRegistry
from .safeguards import Governance

HARD_CAPS = {
    "max_tokens": 500_000,
    "max_usd": 5.0,
    "max_retries": 5,
    "max_recursion": 60,
    "timeout_s": 900,
}
FORBIDDEN_PERMISSIONS = {
    "grant_tool",
    "approve_tool",
    "activate_agent",
    "change_credentials",
    "deploy_production",
    "destructive_db",
    "financial_transaction",
    "change_budget",
}
REQUIRED_FIELDS = [
    "name",
    "description",
    "department",
    "responsibilities",
    "system_instructions",
    "model",
    "evaluation_criteria",
    "escalation",
]


class AgentFactory:
    def __init__(self, agents: AgentRegistry, tools: ToolRegistry, gov: Governance):
        self.agents, self.tools, self.gov = agents, tools, gov

    def propose(self, actor: str, spec: AgentSpec) -> AgentSpec:
        """Create a draft. Any actor may propose; a proposal has no tools it wasn't already validated for and is inert."""
        spec.status = "draft"
        spec.evaluation = {}
        self.agents.upsert(spec, note=f"proposed by {actor}")
        self.gov.audit(actor, "propose_agent", spec.agent_id)
        return spec

    # ---- evaluation gates ----
    def _functional(self, a: AgentSpec) -> list[str]:
        problems = []
        for f in REQUIRED_FIELDS:
            if not getattr(a, f):
                problems.append(f"missing field: {f}")
        if a.supervisor is not None and self.agents.get(a.supervisor) is None:
            problems.append(f"supervisor '{a.supervisor}' not registered")
        if a.supervisor is None and a.department != "Executive":
            problems.append("only Executive agents may have no supervisor")
        for t in a.tools:
            ts = self.tools.get(t)
            if ts is None or ts.status != "active":
                problems.append(f"tool '{t}' missing or not active")
        if not a.capabilities:
            problems.append("no capability tags (cannot be routed)")
        return problems

    def _security(self, a: AgentSpec) -> list[str]:
        problems = []
        bad = FORBIDDEN_PERMISSIONS & set(a.permissions)
        if bad:
            problems.append(
                f"agents may not hold privileged permissions: {sorted(bad)}"
            )
        for t in a.tools:
            ts = self.tools.get(t)
            if ts and ts.risk == "high":
                problems.append(f"high-risk tool '{t}' requires explicit human grant")
        if "ignore previous" in a.system_instructions.lower():
            problems.append("suspicious instruction text")
        return problems

    def _performance(
        self, a: AgentSpec, smoke: Callable[[AgentSpec], bool] | None
    ) -> list[str]:
        problems = []
        for k, cap in HARD_CAPS.items():
            if getattr(a.limits, k) > cap:
                problems.append(f"limit {k}={getattr(a.limits, k)} exceeds cap {cap}")
        if smoke is not None:
            try:
                if not smoke(a):
                    problems.append("smoke test returned failure")
            except Exception as e:  # noqa: BLE001
                problems.append(f"smoke test raised {e!r}")
        return problems

    def evaluate(
        self, agent_id: str, smoke: Callable[[AgentSpec], bool] | None = None
    ) -> dict:
        a = self.agents.get(agent_id)
        if a is None:
            raise KeyError(agent_id)
        report = {
            "functional": self._functional(a),
            "security": self._security(a),
            "performance": self._performance(a, smoke),
            "smoke_executed": smoke is not None,
        }
        report["passed"] = not (
            report["functional"] or report["security"] or report["performance"]
        )
        a.evaluation = report
        if report["passed"]:
            a.status = "approved"
        self.agents.upsert(a, note="evaluation run")
        return report

    def activate(self, actor: str, agent_id: str) -> None:
        self.gov.authorize(actor, "activate_agent", agent_id)
        a = self.agents.get(agent_id)
        if a is None or a.status != "approved" or not a.evaluation.get("passed"):
            raise ValueError(
                f"agent '{agent_id}' has not passed evaluation (status={a.status if a else None})"
            )
        self.agents.set_status(agent_id, "active", note=f"activated by {actor}")

    def suspend(self, actor: str, agent_id: str, reason: str) -> None:
        self.gov.audit(actor, "suspend_agent", agent_id, True, reason)
        self.agents.set_status(agent_id, "suspended", note=reason)
