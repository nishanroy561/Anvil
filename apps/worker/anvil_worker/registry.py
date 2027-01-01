"""Plugin pricing registry (plan/plugins.md).

Resolver exceptions are caught and skipped; cloud mode loads built-ins only
(ADR-0012).
"""

import logging
from collections.abc import Callable
from functools import partial

from .config import get_settings

log = logging.getLogger(__name__)

PRICING_ENTRY_POINT = "anvil.pricing"

PriceResolver = Callable[[str], tuple[float, float] | None]

_pricing_resolvers: list[tuple[str, PriceResolver]] = []


def register_pricing_resolver(name: str, resolver: PriceResolver) -> bool:
    """First registration wins; duplicate names are rejected."""
    if any(existing == name for existing, _ in _pricing_resolvers):
        log.error("pricing resolver %r already registered; ignoring duplicate", name)
        return False
    _pricing_resolvers.append((name, resolver))
    return True


def load_pricing_resolvers() -> None:
    """Load built-in pricing plus configured overrides, then entry points (unless cloud mode)."""
    from .pricing import build_price_table
    from .pricing import resolve as builtin_resolve

    prices = build_price_table(get_settings().anvil_model_pricing_json)
    _pricing_resolvers.clear()
    register_pricing_resolver("builtin", partial(builtin_resolve, prices=prices))

    if get_settings().deployment_mode == "cloud":
        log.info("cloud mode: skipping external pricing resolvers (ADR-0012)")
        return

    try:
        from importlib.metadata import entry_points

        for entry_point in entry_points(group=PRICING_ENTRY_POINT):
            try:
                register_pricing_resolver(entry_point.name, entry_point.load())
                log.info("loaded pricing resolver %r", entry_point.name)
            except Exception:
                log.exception("pricing resolver %r failed to load; skipping", entry_point.name)
    except Exception:
        log.exception("pricing entry-point discovery failed; using built-ins only")


def resolve_price(model: str | None) -> tuple[float, float] | None:
    """Return `(input_per_1m, output_per_1m)` from the first matching resolver, or None."""
    if not model:
        return None
    if not _pricing_resolvers:
        load_pricing_resolvers()

    for name, resolver in _pricing_resolvers:
        try:
            price = resolver(model)
        except Exception:
            log.exception("pricing resolver %r raised for model %r; skipping", name, model)
            continue
        if price is not None:
            return price
    return None
