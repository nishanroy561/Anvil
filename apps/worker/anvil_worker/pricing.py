"""Model pricing in USD per 1M tokens (input, output). Unknown -> None.

Operators can add or replace rates with `ANVIL_MODEL_PRICING_JSON`. Bad config is
logged and skipped: a pricing typo must never stop ingestion.
"""

import json
import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# Far above any real price. Costs are stored as Numeric(12, 6), and one overflow
# would fail the whole ingest batch, so a mistyped huge rate is rejected here.
MAX_RATE_PER_MTOK = 10_000.0

PRICES_PER_MTOK: dict[str, tuple[float, float]] = {
    # Anthropic list prices; Sonnet 5 uses list rather than intro price.
    "claude-fable-5": (10.00, 50.00),
    "claude-opus-4-8": (5.00, 25.00),
    "claude-opus-4-7": (5.00, 25.00),
    "claude-opus-4-6": (5.00, 25.00),
    "claude-sonnet-5": (3.00, 15.00),
    "claude-sonnet-4-6": (3.00, 15.00),
    "claude-haiku-4-5": (1.00, 5.00),
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-2.0-flash": (0.10, 0.40),
    "gpt-4o": (2.50, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    # Keyed with groq/ prefix (ADR-0020) since host sets price, not model family.
    "groq/llama-3.3-70b-versatile": (0.59, 0.79),
    "groq/llama-3.1-8b-instant": (0.05, 0.08),
    "groq/openai/gpt-oss-120b": (0.15, 0.60),
    "groq/openai/gpt-oss-20b": (0.075, 0.30),
    "groq/qwen/qwen3.6-27b": (0.60, 3.00),
    # groq/compound omitted: pass-through pricing has no fixed per-token rate.
}


def _valid_rate(value: Any) -> bool:
    return isinstance(value, float) and 0 <= value <= MAX_RATE_PER_MTOK


def load_overrides(source: str | None) -> dict[str, tuple[float, float]]:
    """Parse custom rates from inline JSON (starts with `{`) or a JSON file path."""
    source = (source or "").strip()
    if not source:
        return {}

    try:
        # utf-8-sig also accepts the BOM that Windows editors add.
        text = source if source.startswith("{") else Path(source).read_text(encoding="utf-8-sig")
        # parse_int=float leaves one numeric type to validate; booleans stay bool.
        data = json.loads(text, parse_int=float)
    except (OSError, ValueError, RecursionError) as exc:
        log.warning("ANVIL_MODEL_PRICING_JSON ignored, using built-in prices: %s", exc)
        return {}
    if not isinstance(data, dict):
        log.warning("ANVIL_MODEL_PRICING_JSON ignored, using built-in prices: not a JSON object")
        return {}

    overrides: dict[str, tuple[float, float]] = {}
    for model, rates in data.items():
        price_in = rates.get("input") if isinstance(rates, dict) else None
        price_out = rates.get("output") if isinstance(rates, dict) else None
        if not (_valid_rate(price_in) and _valid_rate(price_out)):
            log.warning(
                "ANVIL_MODEL_PRICING_JSON: skipping %r; "
                "'input' and 'output' must both be numbers from 0 to %g (USD per 1M tokens)",
                model,
                MAX_RATE_PER_MTOK,
            )
            continue
        overrides[model.lower()] = (price_in, price_out)
    log.info("loaded custom pricing for %d model(s)", len(overrides))
    return overrides


def build_price_table(source: str | None) -> dict[str, tuple[float, float]]:
    """Return a new table with overrides merged over the built-in prices."""
    return {**PRICES_PER_MTOK, **load_overrides(source)}


def resolve(
    model: str | None, prices: Mapping[str, tuple[float, float]] = PRICES_PER_MTOK
) -> tuple[float, float] | None:
    if not model:
        return None
    return prices.get(model.lower())
