"""USD per 1M tokens (input, output). Approximate list prices; update when they change."""
from __future__ import annotations

PRICES: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-4.1-nano": (0.10, 0.40),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1": (2.00, 8.00),
    "text-embedding-3-small": (0.02, 0.0),
    "offline": (0.0, 0.0),
}


def cost_of(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    base = next((k for k in sorted(PRICES, key=len, reverse=True) if model.startswith(k)), None)
    pin, pout = PRICES.get(base or "", (0.0, 0.0))
    return (prompt_tokens * pin + completion_tokens * pout) / 1_000_000
