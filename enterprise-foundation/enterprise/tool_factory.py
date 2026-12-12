"""Tool Factory: build, test, approve and assign tools. Agents may PROPOSE tools; only human/system actors approve or grant."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

import httpx
from langchain_core.tools import StructuredTool

from .registry import AgentRegistry, ToolRegistry, ToolSpec
from .safeguards import Governance


class ToolFactory:
    def __init__(
        self,
        tools: ToolRegistry,
        agents: AgentRegistry,
        gov: Governance,
        http_transport: httpx.BaseTransport | None = None,
    ):
        self.tools, self.agents, self.gov = tools, agents, gov
        self._impl: dict[str, Callable[..., Any]] = {}
        self._transport = http_transport  # injectable for tests

    # ---- building ----
    def register_python(
        self, spec: ToolSpec, fn: Callable[..., Any], actor: str = "system:tool_factory"
    ) -> ToolSpec:
        spec.kind = "python"
        self._impl[spec.tool_id] = fn
        self.tools.upsert(spec, note=f"registered by {actor}")
        self.gov.audit(actor, "register_tool", spec.tool_id)
        return spec

    def attach_impl(self, tool_id: str, fn: Callable[..., Any]) -> None:
        self._impl[tool_id] = fn

    def build_rest_tool(
        self,
        tool_id: str,
        name: str,
        description: str,
        base_url: str,
        allowed_hosts: list[str],
        method: str = "GET",
        test_cases: list[dict] | None = None,
        actor: str = "system:tool_factory",
    ) -> ToolSpec:
        host = urlparse(base_url).hostname or ""
        if host not in allowed_hosts:
            raise ValueError(f"host '{host}' is not in allowed_hosts {allowed_hosts}")
        spec = ToolSpec(
            tool_id=tool_id,
            name=name,
            description=description,
            kind="rest_api",
            config={
                "base_url": base_url,
                "allowed_hosts": allowed_hosts,
                "method": method.upper(),
            },
            input_schema={
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "params": {"type": "object"},
                },
            },
            risk="medium" if method.upper() != "GET" else "low",
            test_cases=test_cases or [],
        )
        self.tools.upsert(spec, note=f"built by {actor}")
        self.gov.audit(actor, "build_rest_tool", tool_id)
        return spec

    def propose(self, actor: str, spec: ToolSpec) -> ToolSpec:
        """Any actor (including agents) may propose a DRAFT tool. It is inert until tested and approved."""
        spec.status = "draft"
        self.tools.upsert(spec, note=f"proposed by {actor}")
        self.gov.audit(actor, "propose_tool", spec.tool_id)
        return spec

    # ---- executing ----
    def _call_rest(
        self, spec: ToolSpec, path: str = "", params: dict | None = None
    ) -> str:
        cfg = spec.config
        url = cfg["base_url"].rstrip("/") + "/" + path.lstrip("/")
        if (urlparse(url).hostname or "") not in cfg["allowed_hosts"]:
            raise PermissionError("host not allowed")
        with httpx.Client(transport=self._transport, timeout=20) as c:
            r = c.request(cfg["method"], url, params=params or {})
            r.raise_for_status()
            return r.text[:20000]

    def run(self, tool_id: str, **kwargs: Any) -> Any:
        spec = self.tools.get(tool_id)
        if spec is None:
            raise KeyError(tool_id)
        if spec.kind == "python":
            return self._impl[tool_id](**kwargs)
        if spec.kind == "rest_api":
            return self._call_rest(spec, **kwargs)
        raise NotImplementedError(
            f"tool kind '{spec.kind}' is not operational yet (Phase 2: MCP/SQL adapters)"
        )

    # ---- testing & approval ----
    def test(self, tool_id: str) -> dict:
        spec = self.tools.get(tool_id)
        if spec is None:
            raise KeyError(tool_id)
        if not spec.test_cases:
            return {
                "tool_id": tool_id,
                "passed": False,
                "reason": "no test cases defined",
                "results": [],
            }
        results = []
        for case in spec.test_cases:
            try:
                out = self.run(tool_id, **case.get("input", {}))
                expect = case.get("expect_contains")
                ok = expect is None or str(expect) in (
                    out if isinstance(out, str) else json.dumps(out, default=str)
                )
                results.append({"input": case.get("input"), "ok": ok})
            except Exception as e:  # noqa: BLE001
                results.append(
                    {"input": case.get("input"), "ok": False, "error": repr(e)}
                )
        passed = all(r["ok"] for r in results)
        spec.metrics["last_test"] = {"passed": passed, "n": len(results)}
        self.tools.upsert(spec, note="test run")
        return {"tool_id": tool_id, "passed": passed, "results": results}

    def approve(self, actor: str, tool_id: str) -> None:
        self.gov.authorize(actor, "approve_tool", tool_id)
        report = self.test(tool_id)
        if not report["passed"]:
            raise ValueError(f"tool '{tool_id}' failed tests; cannot approve: {report}")
        self.tools.set_status(tool_id, "active", note=f"approved by {actor}")

    def grant(
        self,
        actor: str,
        agent_id: str,
        tool_id: str,
        human_approved_high_risk: bool = False,
    ) -> None:
        self.gov.authorize(actor, "grant_tool", f"{agent_id}<-{tool_id}")
        tool, agent = self.tools.get(tool_id), self.agents.get(agent_id)
        if tool is None or agent is None:
            raise KeyError("unknown agent or tool")
        if tool.status != "active":
            raise ValueError(f"tool '{tool_id}' is not active (status={tool.status})")
        if tool.risk == "high" and not (
            human_approved_high_risk and actor.startswith("human:")
        ):
            raise PermissionError("high-risk tools require explicit human approval")
        if tool_id not in agent.tools:
            agent.tools.append(tool_id)
            self.agents.upsert(agent, note=f"granted {tool_id} by {actor}")

    def revoke(self, actor: str, agent_id: str, tool_id: str) -> None:
        self.gov.authorize(actor, "revoke_tool", f"{agent_id}<-{tool_id}")
        agent = self.agents.get(agent_id)
        if agent and tool_id in agent.tools:
            agent.tools.remove(tool_id)
            self.agents.upsert(agent, note=f"revoked {tool_id} by {actor}")

    # ---- LangChain integration (least privilege: only an agent's own granted, active tools) ----
    def langchain_tools_for(self, agent_id: str) -> list[StructuredTool]:
        agent = self.agents.get(agent_id)
        out: list[StructuredTool] = []
        for tid in agent.tools if agent else []:
            spec = self.tools.get(tid)
            if (
                spec is None
                or spec.status != "active"
                or spec.kind not in ("python", "rest_api")
            ):
                continue
            out.append(self._as_lc(spec))
        return out

    def _as_lc(self, spec: ToolSpec) -> StructuredTool:
        if spec.kind == "python":
            return StructuredTool.from_function(
                func=self._impl[spec.tool_id],
                name=spec.tool_id,
                description=spec.description,
            )

        def _rest(path: str = "", params: dict | None = None) -> str:
            return self._call_rest(spec, path=path, params=params)

        return StructuredTool.from_function(
            func=_rest, name=spec.tool_id, description=spec.description
        )
