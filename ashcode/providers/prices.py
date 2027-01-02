"""What a request cost, in US dollars per million tokens (Anthropic's list prices, Dec 2026).

Costs shown in AshCode are estimates from the usage each response reports: the bill from the
provider is the real number. Prices for any model can be set or corrected in settings:
    "prices": {"some-model": {"input": 1.0, "output": 4.0, "cache_read": 0.1}}
"""

from __future__ import annotations

from typing import Any, Dict, Optional

# model id -> input, output, cache read (per 1M tokens). Cache writes (5 minute) cost 1.25x input.
CLAUDE: Dict[str, Dict[str, float]] = {
    "claude-fable-5-2": {"input": 8.0, "output": 40.0, "cache_read": 0.20},
    "claude-mythos-5-2": {"input": 8.0, "output": 40.0, "cache_read": 0.20},
    "claude-fable-5-1": {"input": 10.0, "output": 50.0, "cache_read": 0.25},
    "claude-mythos-5-1": {"input": 10.0, "output": 50.0, "cache_read": 0.25},
    "claude-fable-5": {"input": 10.0, "output": 50.0, "cache_read": 1.00},
    "claude-opus-5-6": {"input": 4.0, "output": 20.0, "cache_read": 0.20},
    "claude-opus-5-5": {"input": 4.0, "output": 20.0, "cache_read": 0.20},
    "claude-opus-5": {"input": 5.0, "output": 25.0, "cache_read": 0.50},
    "claude-opus-4-8": {"input": 5.0, "output": 25.0, "cache_read": 0.50},
    "claude-opus-4-7": {"input": 5.0, "output": 25.0, "cache_read": 0.50},
    "claude-opus-4-6": {"input": 5.0, "output": 25.0, "cache_read": 0.50},
    "claude-sonnet-5-6": {"input": 2.0, "output": 10.0, "cache_read": 0.10},
    "claude-sonnet-5-5": {"input": 2.0, "output": 10.0, "cache_read": 0.10},
    "claude-sonnet-5": {"input": 2.0, "output": 10.0, "cache_read": 0.20},
    "claude-mythos-5": {"input": 10.0, "output": 50.0, "cache_read": 1.00},
    "claude-sonnet-4-6": {"input": 3.0, "output": 15.0, "cache_read": 0.30},
    # Haiku 5.5: prompts over 100K tokens cost $0.50 / $2.50
    "claude-haiku-5-5": {"input": 0.10, "output": 0.50, "cache_read": 0.01,
                         "long_input": 0.50, "long_output": 2.50, "long_after": 100_000},
    "claude-haiku-4-5": {"input": 1.0, "output": 5.0, "cache_read": 0.10},
}


def price_for(model: str, overrides: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, float]]:
    table = dict(CLAUDE)
    for key, value in (overrides or {}).items():
        if isinstance(value, dict):
            table[key] = {k: float(v) for k, v in value.items() if isinstance(v, (int, float))}
    if model in table:
        return table[model]
    # a dated or suffixed id ("claude-opus-5-6[1m]"): the longest known prefix
    best = max((k for k in table if model.startswith(k)), key=len, default="")
    return table.get(best)


def cost(model: str, usage: Dict[str, Any], overrides: Optional[Dict[str, Any]] = None) -> Optional[float]:
    """Dollars for one response. usage: input_tokens, output_tokens, cache_read_tokens,
    cache_write_tokens (uncached input only in input_tokens)."""
    price = price_for(model, overrides)
    if not price:
        return None
    fresh = int(usage.get("input_tokens") or 0)
    read = int(usage.get("cache_read_tokens") or 0)
    write = int(usage.get("cache_write_tokens") or 0)
    out = int(usage.get("output_tokens") or 0)
    p_in, p_out = price["input"], price["output"]
    if price.get("long_after") and fresh + read + write > price["long_after"]:
        p_in, p_out = price.get("long_input", p_in), price.get("long_output", p_out)
    total = fresh * p_in + write * p_in * 1.25 + read * price.get("cache_read", p_in * 0.1) + out * p_out
    return total / 1_000_000


def money(value: Optional[float]) -> str:
    if value is None:
        return ""
    if value < 0.01:
        return "<$0.01" if value > 0 else "$0.00"
    return f"${value:,.2f}"
