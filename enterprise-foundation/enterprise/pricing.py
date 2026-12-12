"""Cost accounting. Prices are NOT hard-coded (they change and must not be invented).
Point ENTERPRISE_PRICING_FILE at JSON like {"anthropic:claude-sonnet-5-5": {"input_per_mtok": X, "output_per_mtok": Y}}
using values from the provider's published price list. Unknown model => cost 0.0 and `priced=False`."""

from __future__ import annotations

import json
import os


def load_prices(path: str | None = None) -> dict:
    path = path or os.getenv("ENTERPRISE_PRICING_FILE", "")
    return json.loads(open(path).read()) if path and os.path.exists(path) else {}


def cost_usd(
    model: str, input_tokens: int, output_tokens: int, prices: dict | None = None
) -> tuple[float, bool]:
    p = (prices if prices is not None else load_prices()).get(model)
    if not p:
        return 0.0, False
    return (
        input_tokens * p["input_per_mtok"] + output_tokens * p["output_per_mtok"]
    ) / 1_000_000, True
