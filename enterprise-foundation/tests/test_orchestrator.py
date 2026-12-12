import threading

import pytest
from enterprise.memory import Scope
from enterprise.orchestrator import Orchestrator, Outcome, Task, validate_plan


def make(ent, executor, planner=None, validator=None):
    return Orchestrator(
        ent.db,
        ent.settings,
        ent.agent_registry,
        ent.memory,
        ent.gov,
        ent.telemetry,
        planner or (lambda o, c, x: []),
        executor,
        validator,
        on_gap=ent.on_gap,
    )


def plan3():
    return [
        Task(id="a", title="research", capability="research"),
        Task(id="b", title="more", capability="research"),
        Task(id="c", title="report", capability="reporting", depends_on=["a", "b"]),
    ]


def test_dependency_order_and_context(ent):
    calls = []

    def ex(agent, task, deps, oid):
        calls.append((task.id, sorted(deps)))
        return Outcome(f"{task.id}-done", tokens=10)

    r = make(ent, ex).run("objective", plan=plan3())
    assert r.status == "completed" and r.spent_tokens == 30
    assert calls[-1] == ("c", ["a", "b"])
    assert (
        ent.db.query(
            "SELECT status FROM tasks WHERE id LIKE ?", (f"{r.objective_id}:c",)
        )[0]["status"]
        == "done"
    )
    assert ent.memory.search(Scope("system:t"), "objective", include_unverified=True)


def test_retry_rotates_agent_and_recovers(ent):
    seen = []

    def ex(agent, task, deps, oid):
        seen.append(agent.agent_id)
        if len(seen) == 1:
            raise RuntimeError("transient")
        return Outcome("ok")

    r = make(ent, ex).run("x", plan=[Task(id="a", title="t", capability="research")])
    assert r.status == "completed" and len(seen) == 2


def test_failure_blocks_dependents(ent):
    def ex(agent, task, deps, oid):
        if task.id == "a":
            raise RuntimeError("boom")
        return Outcome("ok")

    r = make(ent, ex).run("x", plan=plan3())
    assert r.status == "partial"
    assert "a" in r.failures and "c" in r.failures and "b" in r.results


def test_missing_capability_creates_gap_and_draft_proposal(ent):
    r = make(ent, lambda *a: Outcome("ok")).run(
        "x", plan=[Task(id="a", title="t", capability="gis_mapping")]
    )
    assert r.status == "failed" and r.gaps == ["gis_mapping"]
    prop = ent.agent_registry.get("proposed_gis_mapping")
    assert prop and prop.status == "draft"  # proposed, NOT active
    assert ent.agent_registry.with_capability("gis_mapping") == []


def test_validation_failure_is_retried_then_fails(ent):
    r = make(ent, lambda *a: Outcome(""), validator=None).run(
        "x", plan=[Task(id="a", title="t", capability="research")]
    )
    assert r.status == "failed"


def test_kill_switch_stops_run(ent):
    def ex(agent, task, deps, oid):
        ent.kill.trip("test")
        return Outcome("ok")

    r = make(ent, ex).run("x", plan=plan3())
    assert r.status == "stopped"
    ent.kill.reset()


def test_budget_stops_run(ent):
    r = make(ent, lambda *a: Outcome("ok", tokens=10**9)).run("x", plan=plan3())
    assert r.status == "stopped" and "_budget" in r.failures


def test_parallel_tasks_run_concurrently(ent):
    barrier = threading.Barrier(2, timeout=5)

    def ex(agent, task, deps, oid):
        if task.id in ("a", "b"):
            barrier.wait()  # only passes if a and b are in flight simultaneously
        return Outcome("ok")

    assert make(ent, ex).run("x", plan=plan3()).status == "completed"


def test_plan_validation():
    with pytest.raises(ValueError):
        validate_plan(
            [
                Task(id="a", title="", capability="c", depends_on=["b"]),
                Task(id="b", title="", capability="c", depends_on=["a"]),
            ],
            10,
        )
    with pytest.raises(ValueError):
        validate_plan([Task(id="a", title="", capability="c", depends_on=["zzz"])], 10)


def test_resume_skips_completed_tasks(ent):
    ran = []

    def ex(agent, task, deps, oid):
        ran.append(task.id)
        if task.id == "b" and ran.count("b") <= 3:  # fails all 3 attempts on first run
            raise RuntimeError("down")
        return Outcome("ok")

    o = make(ent, ex)
    r1 = o.run("x", plan=plan3())
    assert r1.status == "partial" and ran.count("a") == 1
    r2 = o.resume(r1.objective_id)
    assert r2.status == "completed" and ran.count("a") == 1  # 'a' was not re-run
    assert set(r2.results) == {"a", "b", "c"}
