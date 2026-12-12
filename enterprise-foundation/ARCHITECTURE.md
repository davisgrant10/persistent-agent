# Architecture (Phase 1)

```
FastAPI (api.py) ──> Enterprise (master.py, composition root)
  ├─ Governance/KillSwitch/Budget (safeguards.py)  audit log + privileged-action gate
  ├─ AgentRegistry / ToolRegistry (registry.py)    AGENT_REGISTRY.json / TOOL_REGISTRY.json, versioned
  ├─ AgentFactory  propose -> evaluate(functional, security, performance) -> activate (human/system only)
  ├─ ToolFactory   propose/build -> test -> approve -> grant (human/system only), REST host allowlist
  ├─ MemoryStore   SQLite, namespaced, provenance + confidence + versions; unverified != knowledge
  ├─ Orchestrator  plan -> assign by capability -> concurrent tasks -> retry/rotate agent -> validate -> lessons
  │                missing capability => recorded gap + DRAFT agent proposal
  ├─ Telemetry     local events table always; LangSmith traceable only if LANGSMITH_API_KEY + tracing=true
  └─ Master Deep Agent  (deepagents.create_deep_agent): tools list/recall/propose/run_objective; Executive agents as subagents
```

Trust model: actors are `human:*`, `system:*` or `agent:*`. Agents may *propose* (agents, tools, memory) but can never approve tools, grant tools,
activate agents, verify memory, change budgets or credentials. Denials are audited.

Stack versions verified in the build env: deepagents 0.7.49, langgraph 1.3.3, langchain 1.6.0, langsmith 0.16.12, fastapi 0.168, pydantic 2.14, Python 3.13.
Division separation (Phase 3) will use memory namespaces `application:<division>` plus per-division tool grants.
