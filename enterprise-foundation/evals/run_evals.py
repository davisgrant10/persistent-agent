"""Regression evals for the Agent Factory gates (deterministic, offline). Usage: python evals/run_evals.py [--upload]
--upload pushes the dataset to LangSmith (requires LANGSMITH_API_KEY)."""

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from enterprise.config import Settings
from enterprise.master import Enterprise
from enterprise.observability import ensure_langsmith_dataset
from enterprise.registry import AgentSpec, Limits
from enterprise.seed import bootstrap

DS = Path(__file__).parent / "datasets" / "agent_gates.json"


def build(case: str) -> AgentSpec:
    kw = dict(
        agent_id=case,
        name=case,
        description="d",
        department="Engineering",
        supervisor="chief_technology",
        responsibilities=["x"],
        system_instructions="x",
        evaluation_criteria=["x"],
        capabilities=["c"],
        tools=["memory_recall"],
    )
    if case == "unknown_supervisor":
        kw["supervisor"] = "nobody"
    if case == "self_granted_privileged_permission":
        kw["permissions"] = ["grant_tool"]
    if case == "limits_over_cap":
        kw["limits"] = Limits(max_usd=999)
    return AgentSpec(**kw)


def main() -> int:
    d = tempfile.mkdtemp()
    ent = Enterprise(Settings(data_dir=d), root=d)
    bootstrap(ent)
    examples = json.loads(DS.read_text())
    fails = 0
    for ex in examples:
        c = ex["inputs"]["case"]
        ent.agent_factory.propose("eval", build(c))
        got = ent.agent_factory.evaluate(c)["passed"]
        ok = got == ex["outputs"]["passed"]
        fails += not ok
        print(("PASS" if ok else "FAIL"), c, "->", got)
    if "--upload" in sys.argv:
        print(ensure_langsmith_dataset("enterprise-agent-gates", examples))
    print(f"{len(examples) - fails}/{len(examples)} passed")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
