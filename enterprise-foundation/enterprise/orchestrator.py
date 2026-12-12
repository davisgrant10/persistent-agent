"""Task orchestration engine: objective -> plan -> assign -> execute (concurrent, retried, checkpointed) -> consolidate.

Planner and Executor are injected, so the engine is testable offline and model-agnostic.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from pydantic import BaseModel, Field

from .config import Settings
from .db import Database
from .memory import MemoryStore, Scope
from .observability import Telemetry
from .registry import AgentRegistry, AgentSpec
from .safeguards import Budget, BudgetExceeded, EmergencyStop, Governance, now


class Task(BaseModel):
    id: str
    title: str
    capability: str
    instructions: str = ""
    depends_on: list[str] = Field(default_factory=list)


@dataclass
class Outcome:
    text: str
    tokens: int = 0
    usd: float = 0.0


Planner = Callable[[str, list[str], str], list[Task]]
Executor = Callable[[AgentSpec, Task, dict[str, str], str], Outcome]
Validator = Callable[[Task, str], bool]


def validate_plan(tasks: list[Task], max_tasks: int) -> None:
    ids = [t.id for t in tasks]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate task ids")
    if not tasks or len(tasks) > max_tasks:
        raise ValueError(f"plan must contain 1..{max_tasks} tasks (got {len(tasks)})")
    for t in tasks:
        for d in t.depends_on:
            if d not in ids:
                raise ValueError(f"task {t.id} depends on unknown task {d}")
    seen: set[str] = set()
    remaining = {t.id: set(t.depends_on) for t in tasks}
    while remaining:
        ready = [i for i, deps in remaining.items() if deps <= seen]
        if not ready:
            raise ValueError("plan contains a dependency cycle")
        for i in ready:
            seen.add(i)
            del remaining[i]


class LLMPlanner:
    """Asks a chat model for a JSON plan. Needs a configured model + API key; tested with a scripted model."""

    PROMPT = (
        "You are the planning function of an AI enterprise. Break the objective into at most {n} tasks. "
        "Each task needs a capability chosen from: {caps}. If none fits, invent a short snake_case capability name. "
        'Reply with ONLY a JSON list: [{{"id":"t1","title":...,"capability":...,"instructions":...,"depends_on":[]}}].\n'
        "Relevant verified knowledge:\n{ctx}\n\nObjective: {obj}"
    )

    def __init__(self, model, max_tasks: int = 10):
        self.model, self.max_tasks = model, max_tasks

    def __call__(
        self, objective: str, capabilities: list[str], context: str
    ) -> list[Task]:
        msg = self.model.invoke(
            self.PROMPT.format(
                n=self.max_tasks,
                caps=", ".join(capabilities) or "none",
                ctx=context or "(none)",
                obj=objective,
            )
        )
        text = msg.content if isinstance(msg.content, str) else json.dumps(msg.content)
        m = re.search(r"\[.*\]", text, re.S)
        if not m:
            raise ValueError("planner returned no JSON list")
        return [Task.model_validate(x) for x in json.loads(m.group(0))]


@dataclass
class ObjectiveResult:
    objective_id: str
    status: str  # completed | partial | failed | stopped
    results: dict[str, str] = field(default_factory=dict)
    failures: dict[str, str] = field(default_factory=dict)
    gaps: list[str] = field(default_factory=list)
    spent_tokens: int = 0
    spent_usd: float = 0.0


class Orchestrator:
    def __init__(
        self,
        db: Database,
        settings: Settings,
        agents: AgentRegistry,
        memory: MemoryStore,
        gov: Governance,
        telemetry: Telemetry,
        planner: Planner,
        executor: Executor,
        validator: Validator | None = None,
        on_gap: Callable[[str, str], None] | None = None,
    ):
        self.db, self.s, self.agents, self.memory = db, settings, agents, memory
        self.gov, self.tel, self.planner, self.executor = (
            gov,
            telemetry,
            planner,
            executor,
        )
        self.validator = validator or (lambda task, text: bool(text and text.strip()))
        self.on_gap = on_gap
        self.scope = Scope(actor="system:orchestrator")

    # ---- persistence helpers ----
    def _set_task(
        self,
        t: Task,
        oid: str,
        status: str,
        agent: str | None = None,
        attempts: int = 0,
        result: str | None = None,
        error: str | None = None,
    ) -> None:
        self.db.execute(
            "INSERT INTO tasks(id,objective_id,title,capability,depends_on,agent_id,status,attempts,result,error,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET agent_id=excluded.agent_id,status=excluded.status,"
            "attempts=excluded.attempts,result=excluded.result,error=excluded.error,updated_at=excluded.updated_at",
            (
                f"{oid}:{t.id}",
                oid,
                t.title,
                t.capability,
                json.dumps(t.depends_on),
                agent,
                status,
                attempts,
                result,
                error,
                now(),
            ),
        )

    def _context(self, objective: str) -> str:
        words = [w for w in re.findall(r"[a-z]{5,}", objective.lower())][:5]
        hits = {}
        for w in words:
            for r in self.memory.search(self.scope, w, limit=3):
                hits[r["id"]] = (
                    f"- [{r['namespace']}/{r['key']}] {r['value']} (source: {r['source']}, conf {r['confidence']})"
                )
        return "\n".join(hits.values())

    # ---- main entry ----
    def run(
        self, objective: str, oid: str | None = None, plan: list[Task] | None = None
    ) -> ObjectiveResult:
        oid = oid or uuid.uuid4().hex[:12]
        budget = Budget(
            self.s.objective_budget_tokens,
            self.s.objective_budget_usd,
            self.s.max_tasks_per_objective,
        )
        self.db.execute(
            "INSERT OR REPLACE INTO objectives(id,text,status,created_at) VALUES(?,?, 'running', ?)",
            (oid, objective, now()),
        )
        res = ObjectiveResult(oid, "running")
        try:
            self.gov.kill.check()
            caps = sorted(
                {c for a in self.agents.all("active") for c in a.capabilities}
            )
            tasks = plan or self.planner(objective, caps, self._context(objective))
            validate_plan(tasks, self.s.max_tasks_per_objective)
            self.db.execute(
                "UPDATE objectives SET plan=? WHERE id=?",
                (json.dumps([t.model_dump() for t in tasks]), oid),
            )
            done0: dict[str, str] = {}
            for t in tasks:
                prior = self.db.query(
                    "SELECT status,result FROM tasks WHERE id=?", (f"{oid}:{t.id}",)
                )
                if (
                    prior and prior[0]["status"] == "done"
                ):  # resume: keep checkpointed work
                    done0[t.id] = prior[0]["result"]
                else:
                    self._set_task(t, oid, "pending")
            res.results.update(done0)
            self._execute(oid, tasks, budget, res, done0)
        except EmergencyStop as e:
            res.status = "stopped"
            res.failures["_"] = str(e)
        except BudgetExceeded as e:
            res.status = "stopped"
            res.failures["_budget"] = str(e)
        except Exception as e:  # noqa: BLE001  (planning failure etc.)
            res.status = "failed"
            res.failures["_plan"] = repr(e)
        if res.status == "running":
            res.status = (
                "completed"
                if not res.failures and not res.gaps
                else ("partial" if res.results else "failed")
            )
        res.spent_tokens, res.spent_usd = budget.spent_tokens, budget.spent_usd
        self.db.execute(
            "UPDATE objectives SET status=?, result=?, spent_tokens=?, spent_usd=? WHERE id=?",
            (
                res.status,
                json.dumps(
                    {"results": res.results, "failures": res.failures, "gaps": res.gaps}
                ),
                res.spent_tokens,
                res.spent_usd,
                oid,
            ),
        )
        self._record_lessons(objective, res)
        self.tel.record(
            "objective",
            objective[:80],
            objective_id=oid,
            ok=res.status == "completed",
            tokens=res.spent_tokens,
            cost_usd=res.spent_usd,
            detail=res.status,
        )
        return res

    def resume(self, objective_id: str) -> ObjectiveResult:
        """Re-run an interrupted/partial objective from its saved plan; tasks already 'done' are not re-executed."""
        row = self.db.query(
            "SELECT text, plan FROM objectives WHERE id=?", (objective_id,)
        )
        if not row or not row[0]["plan"]:
            raise KeyError(f"no resumable plan for objective {objective_id}")
        plan = [Task.model_validate(x) for x in json.loads(row[0]["plan"])]
        return self.run(row[0]["text"], oid=objective_id, plan=plan)

    def _execute(
        self,
        oid: str,
        tasks: list[Task],
        budget: Budget,
        res: ObjectiveResult,
        done0: dict[str, str] | None = None,
    ) -> None:
        done: dict[str, str] = dict(done0 or {})
        dead: set[str] = set()
        pending = {t.id: t for t in tasks if t.id not in done}
        with ThreadPoolExecutor(max_workers=self.s.max_concurrency) as pool:
            while pending:
                self.gov.kill.check()
                # tasks whose dependency failed/blocked cannot run
                for tid, t in list(pending.items()):
                    if any(d in dead for d in t.depends_on):
                        self._set_task(t, oid, "blocked", error="upstream failed")
                        res.failures[tid] = (
                            "blocked: upstream task failed or lacks capability"
                        )
                        dead.add(tid)
                        del pending[tid]
                ready = [
                    t for t in pending.values() if all(d in done for d in t.depends_on)
                ]
                if not ready:
                    break
                futures = {
                    t.id: pool.submit(
                        self._run_task,
                        oid,
                        t,
                        {d: done[d] for d in t.depends_on},
                        budget,
                    )
                    for t in ready
                }
                for tid, fut in futures.items():
                    t = pending.pop(tid)
                    try:
                        text = fut.result()
                        done[tid] = text
                        res.results[tid] = text
                    except (EmergencyStop, BudgetExceeded):
                        raise
                    except _MissingCapability as e:
                        res.gaps.append(t.capability)
                        res.failures[tid] = str(e)
                        dead.add(tid)
                    except Exception as e:  # noqa: BLE001
                        res.failures[tid] = repr(e)
                        dead.add(tid)

    def _candidates(self, task: Task) -> list[AgentSpec]:
        return self.agents.with_capability(task.capability, active_only=True)

    def _run_task(
        self, oid: str, task: Task, deps: dict[str, str], budget: Budget
    ) -> str:
        candidates = self._candidates(task)
        if not candidates:
            self.db.execute(
                "INSERT INTO gaps(ts,objective_id,capability,proposal) VALUES(?,?,?,?)",
                (
                    now(),
                    oid,
                    task.capability,
                    f"No active agent with capability '{task.capability}'",
                ),
            )
            self._set_task(task, oid, "blocked", error="missing capability")
            if self.on_gap:
                self.on_gap(oid, task.capability)
            raise _MissingCapability(
                f"no active agent for capability '{task.capability}'"
            )
        budget.start_task()
        last_err = "unknown"
        max_attempts = self.s.max_task_retries + 1
        for attempt in range(1, max_attempts + 1):
            self.gov.kill.check()
            agent = candidates[
                (attempt - 1) % len(candidates)
            ]  # rotate to an alternative agent on retry
            self._set_task(task, oid, "running", agent.agent_id, attempt)
            try:
                out = self.executor(agent, task, deps, oid)
                budget.charge(out.tokens, out.usd)
                if not self.validator(task, out.text):
                    raise ValueError("validation failed")
                self._set_task(
                    task, oid, "done", agent.agent_id, attempt, result=out.text
                )
                self.tel.record(
                    "task",
                    f"{agent.agent_id}:{task.capability}",
                    objective_id=oid,
                    ok=True,
                    tokens=out.tokens,
                    cost_usd=out.usd,
                )
                return out.text
            except (EmergencyStop, BudgetExceeded):
                self._set_task(task, oid, "stopped", agent.agent_id, attempt)
                raise
            except Exception as e:  # noqa: BLE001
                last_err = repr(e)
                self.tel.record(
                    "task",
                    f"{agent.agent_id}:{task.capability}",
                    objective_id=oid,
                    ok=False,
                    detail=last_err,
                )
        self._set_task(task, oid, "failed", error=last_err, attempts=max_attempts)
        raise RuntimeError(
            f"task {task.id} failed after {max_attempts} attempts: {last_err}"
        )

    def _record_lessons(self, objective: str, res: ObjectiveResult) -> None:
        ns = "workflows_success" if res.status == "completed" else "workflows_failed"
        summary = f"{res.status}: {len(res.results)} tasks done, failures={list(res.failures)}, gaps={res.gaps}"
        # Stored UNVERIFIED (confidence 0.5): a run outcome is an observation, not established knowledge.
        self.memory.write(
            self.scope,
            ns,
            f"objective:{res.objective_id}",
            f"{objective[:200]} -> {summary}",
            source=f"orchestrator run {res.objective_id}",
            confidence=0.5,
            verified=False,
        )


class _MissingCapability(RuntimeError):
    pass
