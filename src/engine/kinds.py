# src/engine/kinds.py
"""Property kind taxonomy: what a property is and which modules run for it.

Finance-readable summary
------------------------
A property's "kind" is plain-English shorthand for what it is and therefore
which parts of the model apply. An investment (let) property runs the mortgage,
the rental tax and the valuation; your own home runs the mortgage and the
valuation but no rental tax; an owned-outright property runs the valuation
only. The mapping is data, not branching logic, so a new kind is one line here.

Technical summary
-----------------
``KIND_DEFAULT_TOGGLES`` (kind -> the three module defaults), ``_KIND_ALIASES``
(friendly spellings -> canonical kind), ``DEFAULT_KIND`` and
``VALUATION_ONLY_KINDS`` (the spellings that mean "no mortgage", shared by the
engine, the tools and the test harness). Depends on nothing else in the package.
"""

from __future__ import annotations

from typing import Dict

__all__ = ["KIND_DEFAULT_TOGGLES", "DEFAULT_KIND", "VALUATION_ONLY_KINDS", "is_valuation_only_entry"]


# --- Property kind taxonomy -------------------------------------------------
# A property \"kind\" is plain-English shorthand for what a property is and which
# parts of the model apply to it. It sets the default on/off state of the three
# independent modules; any default can still be overridden per module in the
# meta block. The three kinds modelled today:
#   investment     : a let property. Mortgage on, rental tax on, valuation on.
#   primary        : your own home with a mortgage. Mortgage on, tax off
#                    (no rental return), valuation on.
#   owned_outright : a property with no mortgage. Mortgage off, tax off,
#                    valuation on (value tracking only).
# The mapping is data, not branching logic, so adding a future kind is one line.
KIND_DEFAULT_TOGGLES: Dict[str, Dict[str, bool]] = {
    "investment":     {"mortgage": True,  "tax": True,  "valuation": True},
    "primary":        {"mortgage": True,  "tax": False, "valuation": True},
    "owned_outright": {"mortgage": False, "tax": False, "valuation": True},
}

# Friendly spellings map to a single canonical kind so a config can say
# \"residence\" or \"BTL\" and still resolve to the right module defaults.
_KIND_ALIASES: Dict[str, str] = {
    "investment": "investment",
    "btl": "investment",
    "rental": "investment",
    "let": "investment",
    "primary": "primary",
    "residence": "primary",
    "ppr": "primary",
    "home": "primary",
    "owned_outright": "owned_outright",
    "owned-outright": "owned_outright",
    "outright": "owned_outright",
    "owned": "owned_outright",
}

# A file with no kind (or only the legacy \"mode\") behaves as before: an
# investment property with mortgage, tax, and valuation all on.
DEFAULT_KIND = "investment"

# The canonical set of kind spellings that mean "no mortgage". A valuation-only
# property has no loan, so the baseline tool skips it and the portfolio runner
# routes it to the valuation-only path. Defined once here so the engine, the
# tools and the test harness can never drift apart on what "no mortgage" means.
VALUATION_ONLY_KINDS: frozenset = frozenset(
    {"owned_outright", "owned-outright", "outright", "owned"}
)


def is_valuation_only_entry(entry: dict) -> bool:
    """Return True when a portfolio entry describes a no-mortgage property.

    Finance note: a baseline is the contract-only mortgage schedule, and the
    mortgage tests need a bank feed, so the engine, the tools and the test
    harness all need one answer to "does this portfolio entry have a mortgage
    at all?". A missing ``actuals`` line is the primary signal (it is what makes
    the engine take the valuation-only path); an explicit owned-outright kind is
    also accepted.
    """
    if not entry.get("actuals"):
        return True
    return str(entry.get("property_kind", "")).strip().lower() in VALUATION_ONLY_KINDS
