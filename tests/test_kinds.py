# tests/test_kinds.py
"""Unit tests for the property kind taxonomy and the "no mortgage" predicate.

Finance-readable summary
------------------------
A property's kind decides which modules run for it (mortgage, rental tax,
valuation). The tools and the test harness also need one shared answer to "does
this portfolio entry carry a mortgage at all?". These tests pin the default
toggles per kind and the predicate's truth table, because a wrong answer here
silently skips or runs the wrong modules.
"""
from __future__ import annotations

from src.engine.kinds import (
    DEFAULT_KIND,
    KIND_DEFAULT_TOGGLES,
    VALUATION_ONLY_KINDS,
    is_valuation_only_entry,
)


def test_kind_default_toggles_cover_the_three_kinds():
    """Each canonical kind carries the three module defaults, and none disagrees."""
    assert set(KIND_DEFAULT_TOGGLES) == {"investment", "primary", "owned_outright"}
    for kind, toggles in KIND_DEFAULT_TOGGLES.items():
        assert set(toggles) == {"mortgage", "tax", "valuation"}, kind
        assert all(isinstance(value, bool) for value in toggles.values()), kind

    # Investment: mortgage, rental tax and valuation all on.
    assert KIND_DEFAULT_TOGGLES["investment"] == {"mortgage": True, "tax": True, "valuation": True}
    # A home: mortgage and valuation, no rental tax.
    assert KIND_DEFAULT_TOGGLES["primary"] == {"mortgage": True, "tax": False, "valuation": True}
    # Owned outright: valuation only.
    assert KIND_DEFAULT_TOGGLES["owned_outright"] == {"mortgage": False, "tax": False, "valuation": True}


def test_default_kind_is_investment_and_in_the_toggle_table():
    """A file with no kind behaves as an investment property."""
    assert DEFAULT_KIND == "investment"
    assert DEFAULT_KIND in KIND_DEFAULT_TOGGLES


def test_valuation_only_kinds_are_all_owned_outright_spellings():
    """The canonical no-mortgage spellings are the four owned-outright forms."""
    assert VALUATION_ONLY_KINDS == frozenset({"owned_outright", "owned-outright", "outright", "owned"})


def test_is_valuation_only_entry_truth_table():
    """A missing actuals line means no mortgage; an owned-outright kind also does.

    Why we care
    -----------
    The baseline tool skips valuation-only entries and the portfolio runner
    routes them to the valuation-only path. Both read this single predicate, so
    a wrong answer here would either crash a baseline run or skip a real loan.
    """
    # No actuals feed at all: nothing to reconcile, so valuation-only.
    assert is_valuation_only_entry({"name": "A"}) is True
    assert is_valuation_only_entry({"name": "A", "actuals": None}) is True
    assert is_valuation_only_entry({"name": "A", "actuals": ""}) is True
    # An explicit owned-outright kind is valuation-only even if actuals were given.
    assert is_valuation_only_entry({"name": "A", "actuals": "a.csv", "property_kind": "owned-outright"}) is True
    assert is_valuation_only_entry({"name": "A", "actuals": "a.csv", "property_kind": "Owned_Outright"}) is True
    # A mortgage property with a bank feed runs the loan path.
    assert is_valuation_only_entry({"name": "A", "actuals": "a.csv", "property_kind": "investment"}) is False
    assert is_valuation_only_entry({"name": "A", "actuals": "a.csv"}) is False
