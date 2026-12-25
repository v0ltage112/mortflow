# src/engine/__init__.py
"""
Public facade for the mortgage engine package.

Finance-readable summary
------------------------
This file is the front door of the engine. It does no calculation itself; it
simply re-exports the names callers import so that every existing tool, test and
report keeps working unchanged however the code is organised inside. If a name a
script relied on were missing here, that script would break, so the list below is
the contract the rest of the project depends on.

Technical summary
-----------------
Re-export facade with lazy loading. Names are imported from their submodules on
first use (PEP 562 module ``__getattr__``), so a light tool such as
``tools.doctor`` can import ``src.engine.schema`` without paying for pandas,
simulate or the report layer. The CLI lives in ``cli.py`` and is reached through
``__main__.py`` so ``python -m src.engine`` runs ``main()``.
"""

from __future__ import annotations

import importlib

# The complete public surface that callers may import from ``src.engine``:
# name -> (submodule, attribute). Keeping this explicit makes the re-export
# contract obvious and guards against an accidental omission breaking a caller.
_EXPORTS = {
    # Generic date/numeric helpers.
    "ensure_date": (".helpers", "ensure_date"),
    "ym_int": (".helpers", "ym_int"),
    "eom": (".helpers", "eom"),
    "month_index": (".helpers", "month_index"),
    "clamp_day": (".helpers", "clamp_day"),
    "pmt": (".helpers", "pmt"),
    "day_count_divisor": (".helpers", "day_count_divisor"),
    # Input schema (dataclasses) and loaders.
    "RateBlock": (".schema", "RateBlock"),
    "ValuationBlock": (".schema", "ValuationBlock"),
    "Inputs": (".schema", "Inputs"),
    "load_inputs": (".schema", "load_inputs"),
    "load_inputs_with_raw": (".schema", "load_inputs_with_raw"),
    "load_actuals": (".schema", "load_actuals"),
    # Valuation helpers: what a property is worth on a given date.
    "property_value_on": (".valuation", "property_value_on"),
    # Monthly scaffolding and schedule assembly.
    "build_rate_lookup": (".monthly", "build_rate_lookup"),
    "derive_modelling_end": (".monthly", "derive_modelling_end"),
    "month_span": (".monthly", "month_span"),
    "month_tables": (".monthly", "month_tables"),
    # Simulation: payment helper and the core engine.
    "payment_for_month": (".simulate", "payment_for_month"),
    "run_engine": (".simulate", "run_engine"),
    # Reporting / portal-metrics helper used by the smoke tests and the CLI.
    "compute_portal_style_metrics": (".report", "compute_portal_style_metrics"),
}

# The complete public surface (kept as a list for ``from src.engine import *``).
__all__ = list(_EXPORTS)


def __getattr__(name: str):
    """Import and return a public name on first use (lazy re-export)."""
    try:
        module_name, attribute = _EXPORTS[name]
    except KeyError:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from None
    module = importlib.import_module(module_name, __name__)
    value = getattr(module, attribute)
    # Cache on the module so later lookups do not repeat the import.
    globals()[name] = value
    return value


def __dir__():
    """List the public surface for interactive help and autocompletion."""
    return sorted(set(globals()) | set(__all__))
