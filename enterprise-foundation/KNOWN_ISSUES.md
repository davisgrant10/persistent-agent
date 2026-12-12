# Known Issues / Limits (Phase 1)
- No live model has been called: no ANTHROPIC/OPENAI/LANGSMITH keys in this environment. All runtime tests use `ScriptedChatModel`; they prove wiring, not model quality.
- Seeded agents pass structural gates only (`smoke_executed: false`).
- USD cost needs a price file (`ENTERPRISE_PRICING_FILE`); prices are deliberately not hard-coded, so cost is 0 until you supply published prices.
- Memory search is keyword-only; SQLite single-node. Concurrency handled by one lock.
- MCP and SQL tool kinds are declared but not operational.
- `run_objective` blocks the API request; needs background jobs in Phase 2.
- LANGSMITH_TRACING is already `true` in this container without an API key, so tracing stays off (by design) and the LangSmith client warns.
