# Backlog (priority order)
1. Supply credentials; run a live smoke test of master agent + one objective; capture first real LangSmith traces.
2. Cost accounting: model price table -> `usd` in Outcome; budget enforcement uses real numbers (tokens already counted).
3. PostgreSQL/Supabase backend for `Database` (schema is plain SQL) + pgvector semantic memory retrieval.
4. LangGraph checkpointer for deep-agent runs; orchestrator `resume(objective_id)` (task checkpoints already stored).
5. MCP adapter (langchain-mcp-adapters) and read-only SQL tool kinds (currently raise NotImplementedError).
6. LangSmith evaluators: LLM-judge scoring on real outputs; dataset per critical workflow; CI regression gate.
7. Improvement loop: gap -> Agent Architect refines draft -> evaluation -> human activation.
8. Scheduler/event triggers; human approval UI; Dockerfile; division onboarding (Software Development first).
