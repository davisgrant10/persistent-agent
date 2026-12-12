"""Observability: local event metrics always on; LangSmith tracing only when credentials are present."""

from __future__ import annotations

import functools
import time
from collections.abc import Callable
from typing import Any

from .config import Settings
from .db import Database
from .safeguards import now


class Telemetry:
    def __init__(self, db: Database, settings: Settings):
        self.db, self.settings = db, settings

    def record(
        self,
        kind: str,
        name: str,
        *,
        objective_id: str | None = None,
        duration_ms: float | None = None,
        ok: bool | None = None,
        tokens: int | None = None,
        cost_usd: float | None = None,
        detail: str = "",
    ) -> None:
        self.db.execute(
            "INSERT INTO events(ts,kind,name,objective_id,duration_ms,ok,tokens,cost_usd,detail) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                now(),
                kind,
                name,
                objective_id,
                duration_ms,
                None if ok is None else int(ok),
                tokens,
                cost_usd,
                detail[:2000],
            ),
        )

    def timed(self, kind: str, name: str, objective_id: str | None = None):
        """Decorator: records duration/ok to local metrics AND wraps with langsmith.traceable when tracing is active."""

        def deco(fn: Callable) -> Callable:
            traced = fn
            if self.settings.tracing_enabled:
                from langsmith import traceable

                traced = traceable(
                    name=name, run_type="chain" if kind != "tool" else "tool"
                )(fn)

            @functools.wraps(fn)
            def wrapper(*a: Any, **kw: Any):
                t = time.perf_counter()
                try:
                    out = traced(*a, **kw)
                    self.record(
                        kind,
                        name,
                        objective_id=objective_id,
                        duration_ms=(time.perf_counter() - t) * 1000,
                        ok=True,
                    )
                    return out
                except Exception as e:  # noqa: BLE001
                    self.record(
                        kind,
                        name,
                        objective_id=objective_id,
                        duration_ms=(time.perf_counter() - t) * 1000,
                        ok=False,
                        detail=repr(e),
                    )
                    raise

            return wrapper

        return deco

    def summary(self) -> dict:
        rows = self.db.query(
            "SELECT kind, COUNT(*) n, SUM(ok) ok, AVG(duration_ms) avg_ms, SUM(tokens) tok, SUM(cost_usd) usd "
            "FROM events GROUP BY kind"
        )
        return {
            r["kind"]: {
                "count": r["n"],
                "ok": r["ok"] or 0,
                "avg_ms": r["avg_ms"],
                "tokens": r["tok"] or 0,
                "cost_usd": r["usd"] or 0.0,
            }
            for r in rows
        }

    def run_config(self, name: str, tags: list[str] | None = None) -> dict:
        """RunnableConfig for LangChain/LangGraph invocations. Tracing itself is driven by LANGSMITH_* env vars."""
        return {
            "run_name": name,
            "tags": tags or [],
            "metadata": {"environment": self.settings.environment},
            "recursion_limit": self.settings.recursion_limit,
        }


def ensure_langsmith_dataset(name: str, examples: list[dict]) -> str:
    """Upload eval examples to LangSmith. Requires LANGSMITH_API_KEY; raises a clear error otherwise."""
    from langsmith import Client

    client = Client()
    if client.has_dataset(dataset_name=name):
        return f"dataset '{name}' already exists"
    ds = client.create_dataset(dataset_name=name)
    client.create_examples(
        dataset_id=ds.id,
        inputs=[e["inputs"] for e in examples],
        outputs=[e.get("outputs", {}) for e in examples],
    )
    return f"created dataset '{name}' with {len(examples)} examples"
