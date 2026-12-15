"""
Token pricing and USD cost estimation for configured LLM and embedding models (Phase 3, M3.1).
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

# Pricing in USD per 1,000,000 tokens: (input_per_1m, output_per_1m)
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    # Gemini models
    "gemini-3.8-flash": (0.10, 0.40),
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-2.0-flash": (0.10, 0.40),
    # OpenAI models
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1": (2.00, 8.00),
    # Offline / fake models ($0.0)
    "fake-model-v1": (0.0, 0.0),
    "fake-bge-small-en-v1.5": (0.0, 0.0),
    "fake-cross-encoder": (0.0, 0.0),
}


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    """
    Estimate USD cost for a model call from input and output token counts.

    Returns ``0.0`` for fake models and logs a warning before returning ``0.0``
    for unknown models.
    """
    key = model.strip().lower()
    if key.startswith("fake"):
        return 0.0

    rates = MODEL_PRICING_PER_1M.get(key)
    if rates is None:
        logger.warning("Unknown model '%s' in pricing table; returning 0.0 USD.", model)
        return 0.0

    in_rate, out_rate = rates
    in_tok = max(0, int(input_tokens))
    out_tok = max(0, int(output_tokens))
    cost = ((in_tok * in_rate) + (out_tok * out_rate)) / 1_000_000.0
    return round(cost, 6)
