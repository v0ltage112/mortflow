"""Focused unit tests for small helper functions in the engine module.

These helpers are the building blocks used throughout the amortisation engine.
By keeping these tests explicit and well-commented we document the contract of
each helper and demonstrate why the behaviour matters to the larger model.
"""

from datetime import date, datetime

import pandas as pd

from src.engine import day_count_divisor, pmt, property_value_on
from src.engine.helpers import ensure_date, growth_to_decimal, slugify, try_ensure_date


# ---------------------------------------------------------------------------
# Payment helper (`pmt`)
# ---------------------------------------------------------------------------

def test_pmt_zero_rate():
    """Zero-interest payments should evenly split the principal across periods.

    Why we care
    -----------
    The `pmt` helper is a direct port of Excel's PMT function.  Zero-rate cases
    show up during introductory periods or interest holidays.  If this
    behaviour changes, the model would incorrectly accelerate principal
    repayments, triggering false alarms in downstream comparisons with bank
    statements.
    """

    assert abs(pmt(0.0, 10, 1000.0) - 100.0) <= 1e-9


# ---------------------------------------------------------------------------
# Day-count conventions
# ---------------------------------------------------------------------------

def test_day_count_divisor_mapping():
    """Validate the mapping from string codes to numeric divisors.

    Why we care
    -----------
    Interest accrual depends on the chosen day-count convention.  A typo or
    regression in this mapping would quietly corrupt accrued interest values.
    The assertions cover the most common conventions we ingest from lender
    documentation.
    """

    assert day_count_divisor("ACT/365") == 365.0
    assert day_count_divisor("act/360") == 360.0
    assert day_count_divisor("30/360") == 360.0


# ---------------------------------------------------------------------------
# Property valuation helper
# ---------------------------------------------------------------------------

def test_property_value_fallback_growth(inputs):
    """Without explicit valuation blocks the property value should equal price.

    Why we care
    -----------
    `property_value_on` is the shared entry point for the valuation curve.
    Before any revaluation data is provided we expect the function to fall back
    to the purchase price.  This keeps the model aligned with LTV expectations
    and ensures that the absence of valuation blocks does not introduce a spurious
    drift.
    """

    pv = property_value_on(inputs, inputs.drawdown_date)
    assert abs(pv - float(inputs.property_price)) <= 1e-6


# ---------------------------------------------------------------------------
# Lenient date parser (`try_ensure_date`)
# ---------------------------------------------------------------------------

def test_try_ensure_date_handles_lenient_inputs():
    """The lenient parser returns a date for anything readable and None otherwise.

    Why we care
    -----------
    The KPI layer and the portfolio rollup read dates out of CSVs and configs,
    where a missing or malformed value must read as "unknown" rather than stop
    the run. A wrong answer here silently shifts a snapshot date or a payoff
    date, so every accepted shape is pinned.
    """

    assert try_ensure_date(None) is None
    assert try_ensure_date(float("nan")) is None
    assert try_ensure_date(date(2024, 3, 5)) == date(2024, 3, 5)
    # A datetime (and a pandas Timestamp, which is a datetime) keeps only the day.
    assert try_ensure_date(datetime(2024, 3, 5, 13, 45)) == date(2024, 3, 5)
    assert try_ensure_date(pd.Timestamp("2024-03-05 13:45")) == date(2024, 3, 5)
    # Both string spellings are accepted, and a timestamp string falls back to
    # the pandas parser.
    assert try_ensure_date("2024-03-05") == date(2024, 3, 5)
    assert try_ensure_date("2024/03/05") == date(2024, 3, 5)
    assert try_ensure_date("2024-03-05 13:45:00") == date(2024, 3, 5)
    # Anything unreadable is "unknown", never an exception.
    assert try_ensure_date("not a date") is None
    assert try_ensure_date("") is None


def test_ensure_date_parses_strings_and_dates():
    """The strict parser passes a date through and parses an ISO string."""
    assert ensure_date(date(2024, 3, 5)) == date(2024, 3, 5)
    assert ensure_date("2024-03-05") == date(2024, 3, 5)


def test_ensure_date_drops_the_time_part_of_datetimes_and_timestamps():
    """A datetime or pandas Timestamp normalises to a plain date (BACKLOG-116).

    Why we care
    -----------
    Both types pass ``isinstance(x, date)``, so before the fix a spreadsheet or
    pandas value kept its time part and every downstream comparison against a
    plain date was a type mismatch waiting to happen. The contract is one true
    calendar date, so the type must be ``date`` exactly, not ``datetime``.
    """
    from_datetime = ensure_date(datetime(2024, 3, 5, 13, 45))
    assert from_datetime == date(2024, 3, 5)
    assert type(from_datetime) is date

    from_timestamp = ensure_date(pd.Timestamp("2024-03-05 13:45"))
    assert from_timestamp == date(2024, 3, 5)
    assert type(from_timestamp) is date


def test_pmt_zero_or_negative_term_returns_principal():
    """With no (or negative) remaining term the whole balance is due at once."""
    assert pmt(0.005, 0, 1000.0) == 1000.0
    assert pmt(0.005, -3, 1000.0) == 1000.0


def test_growth_to_decimal_accepts_percent_decimal_and_garbage():
    """Growth reads as percent or decimal, and a bad value degrades to zero."""
    assert growth_to_decimal(5) == 0.05
    assert growth_to_decimal(0.05) == 0.05
    assert growth_to_decimal("3") == 0.03
    assert growth_to_decimal(None) == 0.0
    assert growth_to_decimal("oops") == 0.0


def test_slugify_normalises_names():
    """The slug is lower-case, hyphen-joined, with no leading or trailing hyphen."""
    assert slugify("Property A") == "property-a"
    assert slugify("  Property A  ") == "property-a"
    assert slugify("A&B (1)") == "a-b-1"
    assert slugify("") == ""
