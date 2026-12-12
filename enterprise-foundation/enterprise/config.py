"""Central settings. Everything is read from environment variables; nothing is hard-coded or invented."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Settings:
    data_dir: Path = field(
        default_factory=lambda: Path(os.getenv("ENTERPRISE_DATA_DIR", "data"))
    )
    db_path: Path | None = None
    default_model: str = field(
        default_factory=lambda: os.getenv(
            "ENTERPRISE_DEFAULT_MODEL", "anthropic:claude-sonnet-5-5"
        )
    )
    environment: str = field(
        default_factory=lambda: os.getenv("ENTERPRISE_ENV", "development")
    )
    # Execution limits (safeguards)
    max_task_retries: int = int(os.getenv("ENTERPRISE_MAX_RETRIES", "2"))
    max_concurrency: int = int(os.getenv("ENTERPRISE_MAX_CONCURRENCY", "4"))
    max_tasks_per_objective: int = int(os.getenv("ENTERPRISE_MAX_TASKS", "25"))
    recursion_limit: int = int(os.getenv("ENTERPRISE_RECURSION_LIMIT", "40"))
    objective_budget_usd: float = float(
        os.getenv("ENTERPRISE_OBJECTIVE_BUDGET_USD", "5.0")
    )
    objective_budget_tokens: int = int(
        os.getenv("ENTERPRISE_OBJECTIVE_BUDGET_TOKENS", "500000")
    )

    def __post_init__(self) -> None:
        self.data_dir = Path(self.data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        if self.db_path is None:
            self.db_path = self.data_dir / "enterprise.db"

    # --- credential presence checks (never print values) ---
    @property
    def langsmith_ready(self) -> bool:
        return bool(os.getenv("LANGSMITH_API_KEY") or os.getenv("LANGCHAIN_API_KEY"))

    @property
    def tracing_enabled(self) -> bool:
        flag = (
            os.getenv(
                "LANGSMITH_TRACING", os.getenv("LANGCHAIN_TRACING_V2", "")
            ).lower()
            == "true"
        )
        return flag and self.langsmith_ready

    @property
    def anthropic_ready(self) -> bool:
        return bool(os.getenv("ANTHROPIC_API_KEY"))

    @property
    def openai_ready(self) -> bool:
        return bool(os.getenv("OPENAI_API_KEY"))

    def credential_report(self) -> dict:
        return {
            "langsmith_api_key": self.langsmith_ready,
            "langsmith_tracing_active": self.tracing_enabled,
            "anthropic_api_key": self.anthropic_ready,
            "openai_api_key": self.openai_ready,
            "database_url": bool(os.getenv("DATABASE_URL")),
        }
