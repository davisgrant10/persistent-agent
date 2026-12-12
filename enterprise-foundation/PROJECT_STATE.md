# Project State (resume here)
Last verified milestone: Phase 1 foundation, 2026-12-12. `pytest -q` -> 24 passed; evals 4/4.
Next objective: backlog item 1 (credentials + live smoke test), then item 2-3.
Needs from owner: ANTHROPIC_API_KEY, LANGSMITH_API_KEY (and OPENAI_API_KEY optional); decision on GitHub repo (none attached yet; local git only).
Session start routine: read this file -> `pytest -q` -> check KNOWN_ISSUES.md -> pick backlog top item.
Key decisions: SQLite+JSON in Phase 1 (portable SQL); agents propose, humans/system approve; unverified memory never treated as knowledge; tracing gated on env.
