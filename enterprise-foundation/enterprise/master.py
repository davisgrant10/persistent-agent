"""Enterprise wiring + Master Deep Agent.

`Enterprise` is the composition root: it owns the DB, registries, factories, memory, orchestrator and telemetry.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from langchain_core.tools import StructuredTool, tool

from .agent_factory import AgentFactory
from .config import Settings
from .db import Database
from .memory import MemoryStore, Scope
from .observability import Telemetry
from .orchestrator import LLMPlanner, Orchestrator, Outcome, Task
from .pricing import cost_usd
from .registry import AgentRegistry, AgentSpec, ToolRegistry, ToolSpec
from .safeguards import Governance, KillSwitch
from .tool_factory import ToolFactory


class MissingCredentials(RuntimeError):
    pass


def resolve_model(model: Any, settings: Settings):
    """Return a model usable by Deep Agents. Fails early and clearly if the provider key is missing."""
    if isinstance(model, str):
        if model.startswith("anthropic:") and not settings.anthropic_ready:
            raise MissingCredentials(
                "ANTHROPIC_API_KEY is not set; cannot call Claude models."
            )
        if model.startswith("openai:") and not settings.openai_ready:
            raise MissingCredentials(
                "OPENAI_API_KEY is not set; cannot call OpenAI models."
            )
    return model


class Enterprise:
    def __init__(self, settings: Settings | None = None, root: Path | str = "."):
        self.settings = settings or Settings()
        root = Path(root)
        self.db = Database(self.settings.db_path)
        self.kill = KillSwitch()
        self.gov = Governance(self.db, self.kill)
        self.memory = MemoryStore(self.db)
        self.telemetry = Telemetry(self.db, self.settings)
        self.tool_registry = ToolRegistry(root / "TOOL_REGISTRY.json")
        self.agent_registry = AgentRegistry(root / "AGENT_REGISTRY.json")
        self.tool_factory = ToolFactory(
            self.tool_registry, self.agent_registry, self.gov
        )
        self.agent_factory = AgentFactory(
            self.agent_registry, self.tool_registry, self.gov
        )
        self._model_override: Any = None

    # ---- Phase-1 core tools (python) shared by agents via explicit grants ----
    def register_core_tools(self) -> None:
        mem, tf = self.memory, self.tool_factory

        def memory_recall(query: str) -> str:
            """Search verified organizational memory for a keyword. Returns matching entries with sources."""
            rows = mem.search(Scope(actor="agent:tool_runtime"), query, limit=5)
            return (
                json.dumps(
                    [
                        {
                            k: r[k]
                            for k in (
                                "namespace",
                                "key",
                                "value",
                                "source",
                                "confidence",
                            )
                        }
                        for r in rows
                    ]
                )
                or "[]"
            )

        def memory_remember(key: str, value: str, source: str) -> str:
            """Store a research finding as UNVERIFIED memory (requires a source). A human/system must verify it."""
            mem.write(
                Scope(actor="agent:tool_runtime"),
                "research",
                key,
                value,
                source=source,
                confidence=0.5,
            )
            return "stored as unverified research finding"

        def list_registered_agents() -> str:
            """List active agents with department and capability tags."""
            return json.dumps(
                [
                    {
                        "id": a.agent_id,
                        "dept": a.department,
                        "capabilities": a.capabilities,
                    }
                    for a in self.agent_registry.all("active")
                ]
            )

        for fn, case in (
            (
                memory_recall,
                {"input": {"query": "zzz-nothing"}, "expect_contains": "[]"},
            ),
            (
                memory_remember,
                {
                    "input": {"key": "_selftest", "value": "x", "source": "selftest"},
                    "expect_contains": "unverified",
                },
            ),
            (list_registered_agents, {"input": {}, "expect_contains": "["}),
        ):
            existing = self.tool_registry.get(fn.__name__)
            if existing is not None and existing.status == "active":
                tf.attach_impl(fn.__name__, fn)  # restart: specs persist, code does not
                continue
            tf.register_python(
                ToolSpec(
                    tool_id=fn.__name__,
                    name=fn.__name__,
                    description=fn.__doc__ or fn.__name__,
                    test_cases=[case],
                ),
                fn,
            )
            tf.approve("system:bootstrap", fn.__name__)

    # ---- executor that runs a registry agent as a real Deep Agent (needs model credentials) ----
    def deep_agent_for(self, spec: AgentSpec, model: Any = None):
        from deepagents import create_deep_agent

        m = resolve_model(model or self._model_override or spec.model, self.settings)
        return create_deep_agent(
            model=m,
            tools=self.tool_factory.langchain_tools_for(spec.agent_id),
            system_prompt=spec.system_instructions,
            name=spec.agent_id,
        )

    def deep_agent_executor(self, model: Any = None):
        def _exec(
            spec: AgentSpec, task: Task, deps: dict[str, str], oid: str
        ) -> Outcome:
            agent = self.deep_agent_for(spec, model)
            ctx = "\n".join(f"[{k}] {v}" for k, v in deps.items())
            prompt = f"Task: {task.title}\n{task.instructions}\n\nUpstream results:\n{ctx or '(none)'}"
            cfg = self.telemetry.run_config(
                f"{spec.agent_id}:{task.id}", [spec.department, oid]
            )
            cfg["recursion_limit"] = min(
                cfg["recursion_limit"], spec.limits.max_recursion
            )
            out = agent.invoke({"messages": [("user", prompt)]}, config=cfg)
            msgs = out["messages"]
            tokens = sum(
                (getattr(m, "usage_metadata", None) or {}).get("total_tokens", 0)
                for m in msgs
            )
            ins = sum(
                (getattr(m, "usage_metadata", None) or {}).get("input_tokens", 0)
                for m in msgs
            )
            outs = sum(
                (getattr(m, "usage_metadata", None) or {}).get("output_tokens", 0)
                for m in msgs
            )
            usd, _priced = cost_usd(spec.model, ins, outs)
            return Outcome(text=str(msgs[-1].content), tokens=tokens, usd=usd)

        return _exec

    def on_gap(self, oid: str, cap: str) -> None:
        """Capability gap -> draft agent proposal (inert until evaluated and activated by a human/system actor)."""
        aid = f"proposed_{cap}"[:60]
        if self.agent_registry.get(aid) is None:
            self.agent_factory.propose(
                "system:orchestrator",
                AgentSpec(
                    agent_id=aid,
                    name=f"Proposed: {cap}",
                    description=f"Auto-proposed to cover capability '{cap}'",
                    department="Agent Development",
                    supervisor="agent_architect",
                    capabilities=[cap],
                    responsibilities=[f"Handle '{cap}' tasks"],
                    system_instructions=f"You specialise in {cap}. Not yet designed - Agent Architect must refine.",
                    evaluation_criteria=["TBD by Agent Evaluation Specialist"],
                ),
            )

    def orchestrator(
        self, planner=None, executor=None, model: Any = None
    ) -> Orchestrator:
        if planner is None:

            def planner(
                objective, caps, ctx, _m=model
            ):  # resolved lazily so construction never needs credentials
                m = (
                    _m
                    if hasattr(_m, "invoke")
                    else resolve_model(_m or self.settings.default_model, self.settings)
                )
                if isinstance(m, str):
                    from langchain.chat_models import init_chat_model

                    m = init_chat_model(m)
                return LLMPlanner(m)(objective, caps, ctx)

        return Orchestrator(
            self.db,
            self.settings,
            self.agent_registry,
            self.memory,
            self.gov,
            self.telemetry,
            planner,
            executor or self.deep_agent_executor(model),
            on_gap=self.on_gap,
        )

    # ---- Master Deep Agent ----
    def master_tools(self) -> list[StructuredTool]:
        actor = "agent:chief_executive"

        @tool
        def list_agents() -> str:
            """List every registered agent with status, department and capabilities."""
            return json.dumps(
                [
                    {
                        "id": a.agent_id,
                        "status": a.status,
                        "dept": a.department,
                        "caps": a.capabilities,
                    }
                    for a in self.agent_registry.all()
                ]
            )

        @tool
        def list_tools() -> str:
            """List every registered tool with status and risk."""
            return json.dumps(
                [
                    {
                        "id": t.tool_id,
                        "status": t.status,
                        "risk": t.risk,
                        "kind": t.kind,
                    }
                    for t in self.tool_registry.all()
                ]
            )

        @tool
        def recall(query: str) -> str:
            """Search verified enterprise memory."""
            rows = self.memory.search(
                Scope(actor=actor, agent_id="chief_executive", department="Executive"),
                query,
            )
            return json.dumps(
                [
                    {k: r[k] for k in ("namespace", "key", "value", "source")}
                    for r in rows
                ]
            )

        @tool
        def propose_agent(spec_json: str) -> str:
            """Propose a NEW agent as a draft. Provide an AgentSpec as JSON. It stays inert until evaluated and activated by a human/system actor."""
            spec = AgentSpec.model_validate_json(spec_json)
            self.agent_factory.propose(actor, spec)
            return f"draft agent '{spec.agent_id}' proposed; evaluation and activation pending"

        @tool
        def request_activation(agent_id: str) -> str:
            """Ask to activate an evaluated agent. Agents cannot do this themselves; this records the attempt."""
            try:
                self.agent_factory.activate(actor, agent_id)
                return "activated"
            except PermissionError as e:
                return f"DENIED: {e}. A human or system actor must activate it."

        @tool
        def run_objective(objective: str) -> str:
            """Hand an objective to the task orchestration engine (plan, assign, execute, validate)."""
            r = self.orchestrator(model=self._model_override).run(objective)
            return json.dumps(
                {
                    "id": r.objective_id,
                    "status": r.status,
                    "results": r.results,
                    "failures": r.failures,
                    "gaps": r.gaps,
                }
            )

        return [
            list_agents,
            list_tools,
            recall,
            propose_agent,
            request_activation,
            run_objective,
        ]

    MASTER_PROMPT = (
        "You are the Chief Executive Agent of an autonomous AI enterprise. Interpret objectives, check what agents and tools "
        "exist (list_agents, list_tools), recall organizational knowledge, delegate to the orchestration engine (run_objective), "
        "and propose new agents when capability gaps exist. You cannot grant yourself permissions, approve tools or activate agents. "
        "Clearly separate verified results, assumptions, estimates and unresolved findings. Never invent results."
    )

    def build_master_agent(self, model: Any = None):
        """Create the Master Deep Agent. Executive department agents become Deep Agents subagents."""
        from deepagents import create_deep_agent

        self._model_override = model
        m = resolve_model(model or self.settings.default_model, self.settings)
        subs = []
        for a in self.agent_registry.all("active"):
            if a.department == "Executive" and a.agent_id != "chief_executive":
                subs.append(
                    {
                        "name": a.agent_id,
                        "description": a.description,
                        "system_prompt": a.system_instructions,
                        "tools": self.tool_factory.langchain_tools_for(a.agent_id),
                    }
                )
        return create_deep_agent(
            model=m,
            tools=self.master_tools(),
            system_prompt=self.MASTER_PROMPT,
            subagents=subs,
            name="chief_executive",
        )
