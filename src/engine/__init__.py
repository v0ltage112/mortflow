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
Re-export facade. Pulls the public surface from the submodules (``helpers``,
``schema``, ``months``, ``monthly``, ``simulate``, ``valuation``, ``report``)
and exposes it as ``src.engine``. The CLI lives in ``cli.py`` and is reached
through ``__main__.py`` so ``python -m src.engine`` runs ``main()``.
"""

from __future__ import annotations

# Generic date/numeric helpers.
from .helpers import (
    ensure_date,
    ym_int,
    eom,
    month_index,
    clamp_day,
    pmt,
    day_count_divisor,
)

# Input schema (dataclasses) and loaders.
from .schema import (
    RateBlock,
    ValuationBlock,
    Inputs,
    load_inputs,
    load_inputs_with_raw,
    load_actuals,
)

# Valuation helpers: what a property is worth on a given date.
from .valuation import property_value_on

# Monthly scaffolding and schedule assembly.
from .monthly import (
    build_rate_lookup,
    derive_modelling_end,
    month_span,
    month_tables,
)

# Simulation: payment helper and the core engine.
from .simulate import (
    payment_for_month,
    run_engine,
)

# Reporting / portal-metrics helper used by the smoke tests and the CLI.
from .report import compute_portal_style_metrics

# The complete public surface that callers may import from ``src.engine``.
# Keeping this explicit makes the byte-identical re-export contract obvious and
# guards against an accidental omission breaking a downstream import.
__all__ = [
    # helpers
    "ensure_date",
    "ym_int",
    "eom",
    "month_index",
    "clamp_day",
    "pmt",
    "day_count_divisor",
    # schema
    "RateBlock",
    "ValuationBlock",
    "Inputs",
    "load_inputs",
    "load_inputs_with_raw",
    "load_actuals",
    # simulate
    "property_value_on",
    "build_rate_lookup",
    "derive_modelling_end",
    "month_span",
    "month_tables",
    "payment_for_month",
    "run_engine",
    # report
    "compute_portal_style_metrics",
]
