import httpx
import pytest
from enterprise.memory import Scope
from enterprise.registry import AgentRegistry, AgentSpec, ToolSpec
from enterprise.safeguards import Budget, BudgetExceeded, PermissionDenied

AGENT = Scope(
    actor="agent:research_agent",
    agent_id="research_agent",
    department="Research and Intelligence",
)
HUMAN = Scope(actor="human:grant")


def test_bootstrap_activates_roster(ent):
    assert len(ent.agent_registry.all("active")) == 17
    assert all(a.evaluation["passed"] for a in ent.agent_registry.all("active"))
    assert all(
        a.evaluation["smoke_executed"] is False
        for a in ent.agent_registry.all("active")
    )  # honesty flag


def test_registry_persists_and_versions(ent, tmp_path):
    a = ent.agent_registry.get("research_agent")
    a.description = "changed"
    ent.agent_registry.upsert(a, note="edit")
    reloaded = AgentRegistry(tmp_path / "AGENT_REGISTRY.json").get("research_agent")
    assert reloaded.version == a.version and reloaded.history[-1]["note"] == "edit"


def test_agents_cannot_self_escalate(ent):
    with pytest.raises(PermissionDenied):
        ent.gov.authorize("agent:research_agent", "grant_tool")
    with pytest.raises(PermissionDenied):
        ent.tool_factory.grant(
            "agent:research_agent", "research_agent", "memory_remember"
        )
    with pytest.raises(PermissionDenied):
        ent.agent_factory.activate("agent:chief_executive", "research_agent")
    denied = [r for r in ent.gov.recent() if not r["allowed"]]
    assert len(denied) >= 3


def test_draft_agent_blocked_by_gates(ent):
    bad = AgentSpec(
        agent_id="evil",
        name="Evil",
        description="d",
        department="Engineering",
        supervisor="ghost",
        responsibilities=["x"],
        system_instructions="x",
        permissions=["grant_tool"],
        tools=["nope"],
        evaluation_criteria=["x"],
        capabilities=["x"],
    )
    ent.agent_factory.propose("agent:chief_executive", bad)
    rep = ent.agent_factory.evaluate("evil")
    assert not rep["passed"] and rep["functional"] and rep["security"]
    with pytest.raises(ValueError):
        ent.agent_factory.activate("system:test", "evil")


def test_good_agent_activation_flow(ent):
    spec = AgentSpec(
        agent_id="ok_agent",
        name="OK",
        description="d",
        department="Engineering",
        supervisor="chief_technology",
        responsibilities=["x"],
        system_instructions="x",
        tools=["memory_recall"],
        evaluation_criteria=["x"],
        capabilities=["ok_cap"],
    )
    ent.agent_factory.propose("agent:agent_architect", spec)
    assert ent.agent_factory.evaluate("ok_agent", smoke=lambda a: True)["passed"]
    ent.agent_factory.activate("human:grant", "ok_agent")
    assert ent.agent_registry.get("ok_agent").status == "active"


def test_memory_provenance_acl_and_verification(ent):
    m = ent.memory
    m.write(
        AGENT,
        "research",
        "wells",
        "42 wells",
        source="county.pdf",
        confidence=0.7,
        verified=True,
    )
    assert m.read(AGENT, "research", "wells") is None  # agents cannot self-verify
    assert m.read(AGENT, "research", "wells", include_unverified=True)["verified"] == 0
    m.verify(HUMAN, m.read(AGENT, "research", "wells", include_unverified=True)["id"])
    assert m.read(AGENT, "research", "wells")["value"] == "42 wells"
    with pytest.raises(PermissionDenied):
        m.write(
            AGENT, "enterprise", "fact", "x", source="s"
        )  # agents cannot write enterprise knowledge
    with pytest.raises(PermissionDenied):
        m.read(AGENT, "agent:other_agent", "k")
    with pytest.raises(PermissionDenied):
        m.verify(AGENT, 1)
    with pytest.raises(ValueError):
        m.write(HUMAN, "research", "k", "v", source="")
    m.write(
        HUMAN, "research", "wells", "43 wells", source="county.pdf v2", verified=True
    )
    assert [h["version"] for h in m.history("research", "wells")] == [1, 2]
    assert m.search(AGENT, "43")[0]["value"] == "43 wells"


def test_rest_tool_allowlist_and_tests(ent):
    ent.tool_factory._transport = httpx.MockTransport(
        lambda req: httpx.Response(200, text='{"pong": true}')
    )
    ent.tool_factory.build_rest_tool(
        "ping",
        "ping",
        "ping svc",
        "https://api.example.com/",
        ["api.example.com"],
        test_cases=[{"input": {"path": "ping"}, "expect_contains": "pong"}],
    )
    with pytest.raises(ValueError):
        ent.tool_factory.build_rest_tool(
            "x", "x", "x", "https://evil.com/", ["api.example.com"]
        )
    ent.tool_factory.approve("human:grant", "ping")
    ent.tool_factory.grant("human:grant", "backend_engineer", "ping")
    names = [t.name for t in ent.tool_factory.langchain_tools_for("backend_engineer")]
    assert "ping" in names
    assert "pong" in ent.tool_factory.langchain_tools_for("backend_engineer")[
        -1
    ].invoke({"path": "ping"})


def test_tool_without_tests_cannot_be_approved(ent):
    ent.tool_factory.propose(
        "agent:backend_engineer", ToolSpec(tool_id="t", name="t", description="d")
    )
    with pytest.raises(ValueError):
        ent.tool_factory.approve("human:grant", "t")


def test_high_risk_tool_needs_human(ent):
    ent.tool_factory.register_python(
        ToolSpec(
            tool_id="danger",
            name="d",
            description="d",
            risk="high",
            test_cases=[{"input": {}, "expect_contains": "ok"}],
        ),
        lambda: "ok",
    )
    ent.tool_factory.approve("human:grant", "danger")
    with pytest.raises(PermissionError):
        ent.tool_factory.grant("system:x", "backend_engineer", "danger")
    ent.tool_factory.grant(
        "human:grant", "backend_engineer", "danger", human_approved_high_risk=True
    )


def test_budget_limits():
    b = Budget(max_tokens=10, max_usd=1, max_tasks=1)
    b.start_task()
    with pytest.raises(BudgetExceeded):
        b.start_task()
    with pytest.raises(BudgetExceeded):
        b.charge(tokens=11)
