# Known Issues / Limits (Phase 1)
- No live model has been called: no ANTHROPIC/OPENAI/LANGSMITH keys in this environment. All runtime tests use `ScriptedChatModel`; they prove wiring, not model quality.
- Seeded agents pass structural gates only (`smoke_executed: false`).
- `usd` cost is always 0 (token counts only); budgets on USD are not yet meaningful.
- Memory search is keyword-only; SQLite single-node. Concurrency handled by one lock.
- MCP and SQL tool kinds are declared but not operational.
- `run_objective` blocks the API request; needs background jobs in Phase 2.
- Orchestrator has no `resume()` entrypoint yet (state is checkpointed to the `tasks` table).
- LANGSMITH_TRACING is already `true` in this container without an API key, so tracing stays off (by design) and the LangSmith client warns.
