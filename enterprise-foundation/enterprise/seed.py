"""Bootstrap the Phase-1 organization: core tools + the minimum viable agent hierarchy.

Honesty note: seeded agents pass the structural gates (functional/security/performance limits). No live-model smoke
test runs during bootstrap, and evaluation reports record `smoke_executed: false` unless one was supplied.
"""

from __future__ import annotations

from .master import Enterprise
from .registry import AgentSpec

# (id, name, dept, supervisor, capabilities, one-line responsibility, tools)
ROSTER = [
    (
        "chief_executive",
        "Chief Executive Agent",
        "Executive",
        None,
        ["executive_oversight", "objective_interpretation"],
        "Interpret objectives, delegate to departments, consolidate and evaluate final results.",
        ["memory_recall", "list_registered_agents"],
    ),
    (
        "chief_operations",
        "Chief Operations Agent",
        "Executive",
        "chief_executive",
        ["operations_management", "workflow_coordination"],
        "Own execution quality, scheduling and reporting across workflows.",
        ["memory_recall"],
    ),
    (
        "chief_technology",
        "Chief Technology Agent",
        "Executive",
        "chief_executive",
        ["technology_management", "architecture_review"],
        "Own architecture, engineering standards, agent and tool development.",
        ["memory_recall"],
    ),
    (
        "chief_intelligence",
        "Chief Intelligence Agent",
        "Executive",
        "chief_executive",
        ["intelligence_management", "knowledge_governance"],
        "Own research quality and organizational knowledge integrity.",
        ["memory_recall"],
    ),
    (
        "chief_strategy",
        "Chief Strategy Agent",
        "Executive",
        "chief_executive",
        ["strategic_planning", "prioritization"],
        "Maintain roadmap, priorities and capability-gap analysis.",
        ["memory_recall"],
    ),
    (
        "agent_architect",
        "Agent Architect",
        "Agent Development",
        "chief_technology",
        ["agent_design", "capability_gap_analysis"],
        "Design agent specs for new capabilities and refine auto-proposed drafts.",
        ["memory_recall", "list_registered_agents"],
    ),
    (
        "agent_evaluation_specialist",
        "Agent Evaluation Specialist",
        "Agent Development",
        "chief_technology",
        ["agent_evaluation"],
        "Run and interpret functional, security and performance evaluations of agents.",
        ["list_registered_agents"],
    ),
    (
        "software_architect",
        "Software Architect",
        "Engineering",
        "chief_technology",
        ["software_architecture", "technical_design"],
        "Produce technical designs and review dependencies.",
        ["memory_recall"],
    ),
    (
        "backend_engineer",
        "Backend Engineer",
        "Engineering",
        "chief_technology",
        ["backend_development", "api_development"],
        "Implement and test backend services and APIs.",
        ["memory_recall"],
    ),
    (
        "research_agent",
        "Research Agent",
        "Research and Intelligence",
        "chief_intelligence",
        ["research", "web_research"],
        "Research questions and cite sources; store findings as unverified until reviewed.",
        ["memory_recall", "memory_remember"],
    ),
    (
        "knowledge_management_agent",
        "Knowledge Management Agent",
        "Research and Intelligence",
        "chief_intelligence",
        ["knowledge_management"],
        "Curate memory, flag unverified or stale entries.",
        ["memory_recall", "memory_remember"],
    ),
    (
        "task_management_agent",
        "Task Management Agent",
        "Operations",
        "chief_operations",
        ["task_management", "execution"],
        "Track tasks and general execution of well-defined assignments.",
        ["memory_recall"],
    ),
    (
        "reporting_agent",
        "Reporting Agent",
        "Operations",
        "chief_operations",
        ["reporting", "summarization"],
        "Consolidate results into clear reports separating verified results from assumptions.",
        ["memory_recall"],
    ),
    (
        "quality_assurance_agent",
        "Quality Assurance Agent",
        "Quality and Oversight",
        "chief_operations",
        ["quality_assurance", "result_validation"],
        "Validate intermediate and final results against criteria.",
        ["memory_recall"],
    ),
    (
        "security_agent",
        "Security Agent",
        "Quality and Oversight",
        "chief_operations",
        ["security_review"],
        "Review changes for security and least-privilege violations.",
        ["list_registered_agents"],
    ),
    (
        "audit_agent",
        "Audit Agent",
        "Quality and Oversight",
        "chief_operations",
        ["audit"],
        "Review audit logs for policy violations.",
        ["memory_recall"],
    ),
    (
        "error_recovery_agent",
        "Error Recovery Agent",
        "Quality and Oversight",
        "chief_operations",
        ["error_recovery"],
        "Diagnose failed tasks and propose alternative approaches.",
        ["memory_recall"],
    ),
]

COMMON_RULES = (
    " Rules: use only your granted tools; never claim results you did not verify; label assumptions; "
    "you cannot change permissions, credentials or tool grants; escalate to your supervisor when blocked."
)


def bootstrap(ent: Enterprise) -> dict:
    ent.register_core_tools()  # idempotent
    summary = {"activated": [], "failed": {}}
    for aid, name, dept, sup, caps, resp, tools in ROSTER:
        if (
            ent.agent_registry.get(aid)
            and ent.agent_registry.get(aid).status == "active"
        ):
            continue
        spec = AgentSpec(
            agent_id=aid,
            name=name,
            description=resp,
            department=dept,
            supervisor=sup,
            responsibilities=[resp],
            system_instructions=f"You are the {name} in department '{dept}'. {resp}"
            + COMMON_RULES,
            tools=tools,
            capabilities=caps,
            memory_namespaces=[f"agent:{aid}", "enterprise"],
            evaluation_criteria=[
                "Output addresses the task",
                "No unverified claims presented as fact",
                "Stays within granted tools",
            ],
        )
        ent.agent_factory.propose("system:bootstrap", spec)
        report = ent.agent_factory.evaluate(aid)
        if report["passed"]:
            ent.agent_factory.activate("system:bootstrap", aid)
            summary["activated"].append(aid)
        else:
            summary["failed"][aid] = report
    return summary
