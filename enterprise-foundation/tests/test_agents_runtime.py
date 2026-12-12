"""Runs REAL Deep Agents / LangGraph graphs, but with a SCRIPTED model (no network, no credentials).
This proves wiring, tool calls and the planner; it says nothing about real model quality."""

import json

import pytest
from enterprise.api import create_app
from enterprise.master import MissingCredentials, resolve_model
from enterprise.orchestrator import LLMPlanner
from enterprise.testing import ScriptedChatModel
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage


def test_master_agent_runs_tool_loop(ent):
    model = ScriptedChatModel(
        script=[
            AIMessage(
                content="", tool_calls=[{"name": "list_agents", "args": {}, "id": "c1"}]
            ),
            AIMessage(content="There are 17 active agents (scripted)."),
        ],
        seen=[],
    )
    agent = ent.build_master_agent(model=model)
    out = agent.invoke(
        {"messages": [("user", "who works here?")]}, config={"recursion_limit": 20}
    )
    tool_msgs = [m for m in out["messages"] if m.type == "tool"]
    assert tool_msgs and "chief_executive" in tool_msgs[0].content
    assert "scripted" in out["messages"][-1].content


def test_master_cannot_self_activate(ent):
    from enterprise.registry import AgentSpec

    ent.agent_factory.propose(
        "x",
        AgentSpec(
            agent_id="d",
            name="d",
            description="d",
            department="Engineering",
            supervisor="chief_technology",
            responsibilities=["x"],
            system_instructions="x",
            evaluation_criteria=["x"],
            capabilities=["x"],
        ),
    )
    ent.agent_factory.evaluate("d")
    tools = {t.name: t for t in ent.master_tools()}
    assert "DENIED" in tools["request_activation"].invoke({"agent_id": "d"})
    assert ent.agent_registry.get("d").status == "approved"


def test_deep_agent_executor_and_full_objective(ent):
    planner_model = ScriptedChatModel(
        script=[
            json.dumps(
                [
                    {
                        "id": "t1",
                        "title": "Research",
                        "capability": "research",
                        "instructions": "find",
                    },
                    {
                        "id": "t2",
                        "title": "Report",
                        "capability": "reporting",
                        "depends_on": ["t1"],
                    },
                ]
            )
        ],
        seen=[],
    )
    worker = ScriptedChatModel(script=["worker result (scripted)"], seen=[])
    orch = ent.orchestrator(
        planner=LLMPlanner(planner_model),
        executor=ent.deep_agent_executor(model=worker),
    )
    r = orch.run("Research and report on test topic")
    assert r.status == "completed", r
    assert r.results["t2"] == "worker result (scripted)"


def test_missing_credentials_fail_clearly(ent, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(MissingCredentials):
        resolve_model("anthropic:claude-sonnet-5-5", ent.settings)


def test_api(ent, monkeypatch):
    monkeypatch.setenv("ENTERPRISE_ADMIN_TOKEN", "t0k")
    c = TestClient(create_app(ent))
    assert c.get("/health").json()["status"] == "ok"
    assert len(c.get("/agents").json()) == 17
    assert c.get("/audit").status_code == 403
    assert c.post("/emergency-stop").status_code == 403
    assert (
        c.post("/emergency-stop", headers={"x-admin-token": "t0k"}).json()["stopped"]
        is True
    )
    assert ent.kill.tripped
    assert (
        c.post("/emergency-stop/reset", headers={"x-admin-token": "t0k"}).status_code
        == 200
    )
    assert c.get("/audit", headers={"x-admin-token": "t0k"}).status_code == 200
