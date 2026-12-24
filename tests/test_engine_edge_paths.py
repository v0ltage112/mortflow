# tests/test_engine_edge_paths.py
"""Regression tests for engine branches the bundled samples never exercise.

Finance-readable summary
------------------------
The three sample properties are all on the date-based contracts schema, have no
lump-sum overpayments, use the default interest posting order and set an
explicit modelling end date. That means several real code paths sit untested: a
still-legacy (contract-free) inputs file with rate blocks and overpay rules,
one-off lump sums, the post-then-debit posting order, the contractual end-of-
term fallback, and the contract/ladder lookups. These tests drive those paths
directly on small synthetic or bundled inputs so a regression there cannot
hide behind the golden master.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd

from src.engine import Inputs, RateBlock, load_inputs, pmt, run_engine
from src.engine.calendar_ie import CONVENTION_DAY_CLAMP
from src.engine.helpers import month_index
from src.engine.months import _payment_convention_on, derive_modelling_end
from src.engine.schema import ContractualStep
from src.engine.simulate import _ContractIndex, payment_for_month

REPO_ROOT = Path(__file__).resolve().parents[1]
PROPERTY_A_INPUTS = REPO_ROOT / "data_sample" / "property_a" / "inputs.sample.yaml"


def _empty_actuals() -> pd.DataFrame:
    """Return the minimal empty bank frame the engine expects (no actual lines)."""
    return pd.DataFrame(
        {
            "date": pd.Series([], dtype="datetime64[ns]"),
            "type": pd.Series([], dtype=str),
            "amount": pd.Series([], dtype=float),
            "ym": pd.Series([], dtype=int),
            "run_balance": pd.Series([], dtype=float),
        }
    )


def _legacy_inputs(**overrides) -> Inputs:
    """Return a small contract-free (legacy) Inputs: rate blocks, no contracts, no lender.

    Finance note: a one-year loan of 100,000 at 6% with the repayment day on
    month-end. Because the interest posting date is also month-end, the payment
    and the interest posting land on the same day, which is what lets the tests
    see the posting order. ``modelling_end_date`` stays None so the contractual
    end-of-term fallback is exercised.
    """
    payment = round(pmt(0.06 / 12.0, 12, 100000.0), 2)
    base = Inputs(
        property_price=150000.0,
        principal_at_drawdown=100000.0,
        drawdown_date=date(2024, 1, 1),
        total_term_months=12,
        first_payment_date=date(2024, 1, 31),
        known_first_payment=payment,
        repayment_day_default=31,
        property_growth_pa=0.0,
        rate_blocks=[RateBlock(start_month=1, end_month=12, annual_rate=0.06, kind="fixed")],
        strategy_at_refix="RecalculatePayment",
        overpay_rules=[],
        lump_sums=[],
        modelling_end_date=None,
    )
    return base.copy(**overrides) if overrides else base


def _month_row(monthly: pd.DataFrame, ym: int) -> pd.Series:
    """Return the single schedule row for one YYYYMM key."""
    hit = monthly.loc[monthly["ym"] == ym]
    assert len(hit) == 1, f"expected one row for {ym}, found {len(hit)}"
    return hit.iloc[0]


def test_legacy_model_runs_on_rate_blocks_and_reaches_zero():
    """A contract-free inputs file still runs the legacy rate-block path to payoff.

    Why we care
    -----------
    Un-migrated inputs files (no ``contracts:`` key) fall back to the legacy
    month-number rate blocks. No sample exercises that path any more, so this
    pins that the engine schedules the payments, posts interest and clears the
    balance exactly as before.
    """
    monthly, reconcile, events = run_engine(_legacy_inputs(), _empty_actuals())

    assert len(monthly) == 13  # Jan 2024 to the contractual horizon of Jan 2025
    # Month 1 uses the known first payment; every month carries the 6% block rate.
    assert _month_row(monthly, 202401)["total_paid"] == 8606.64
    assert set(monthly["annual_rate"]) == {0.06}
    # Twelve scheduled payments were applied and the loan clears in December.
    assert (events["kind"] == "Payment").sum() == 12
    assert _month_row(monthly, 202412)["model_eom_balance"] == 0.0
    assert reconcile.empty


def test_legacy_refix_recalculates_the_payment_when_the_rate_block_changes():
    """A new rate block at a refix recalculates the payment under RecalculatePayment.

    Finance note: when the rate steps down from 6% to 5% in month 7, the
    projected instalment must fall; carrying the old payment would over-amortise
    the loan and over-state the principal repaid.
    """
    inputs = _legacy_inputs(
        rate_blocks=[
            RateBlock(start_month=1, end_month=6, annual_rate=0.06, kind="fixed"),
            RateBlock(start_month=7, end_month=12, annual_rate=0.05, kind="fixed"),
        ]
    )
    monthly, _, _ = run_engine(inputs, _empty_actuals())

    before = _month_row(monthly, 202406)["total_paid"]
    after = _month_row(monthly, 202407)["total_paid"]
    assert after < before, "a lower rate at the refix must lower the recalculated payment"
    assert set(monthly.loc[monthly["ym"] >= 202407, "annual_rate"]) == {0.05}


def test_legacy_overpay_rules_expand_monthly_and_as_one_offs():
    """Legacy overpay rules: a monthly window repeats, any other repeat applies once."""
    inputs = _legacy_inputs(
        overpay_rules=[
            {"start_month": 2, "end_month": 3, "amount": 100.0, "repeat": "monthly"},
            {"start_month": 5, "amount": 50.0, "repeat": "once"},
        ]
    )
    monthly, _, _ = run_engine(inputs, _empty_actuals())

    assert _month_row(monthly, 202402)["overpayment"] == 100.0
    assert _month_row(monthly, 202403)["overpayment"] == 100.0
    assert _month_row(monthly, 202404)["overpayment"] == 0.0
    assert _month_row(monthly, 202405)["overpayment"] == 50.0
    assert _month_row(monthly, 202406)["overpayment"] == 0.0
    # The total debited in the window includes the extra on top of the instalment.
    row = _month_row(monthly, 202402)
    assert row["total_paid"] == round(row["contractual"] + 100.0, 2)


def test_contractual_ladder_sets_the_contractual_baseline_from_its_start_month():
    """The legacy contractual ladder feeds the contractual column from its start month on."""
    inputs = _legacy_inputs(contractual_ladder=[ContractualStep(start_month=3, amount=900.0)])
    monthly, _, _ = run_engine(inputs, _empty_actuals())

    # Before the confirmed step the baseline is the projected model payment.
    assert _month_row(monthly, 202402)["contractual"] == 8606.64
    # From month 3 the bank-confirmed ladder amount wins.
    assert _month_row(monthly, 202403)["contractual"] == 900.0
    assert _month_row(monthly, 202409)["contractual"] == 900.0


def test_lump_sum_lands_on_its_exact_date_and_keeps_the_split_identity():
    """A one-off lump sum is debited on its date, emitted as ``lump``, and conserves the total.

    Why we care
    -----------
    No bundled sample carries a lump sum, so this branch only runs here. A lump
    must hit the balance on the exact date given, appear in the ``lump`` column
    of that month, and keep ``contractual + overpayment + lump + difference ==
    total_paid`` true to the cent.
    """
    lump_date = date(2024, 6, 15)
    inputs = _legacy_inputs(lump_sums=[{"date": lump_date, "amount": 2500.0}])
    monthly, _, events = run_engine(inputs, _empty_actuals())

    lump_events = events.loc[events["kind"] == "Lump"]
    assert len(lump_events) == 1
    assert lump_events.iloc[0]["date"] == lump_date
    assert float(lump_events.iloc[0]["amount"]) == 2500.0

    row = _month_row(monthly, 202406)
    assert row["lump"] == 2500.0
    assert row["difference"] == 0.0
    assert row["total_paid"] == round(
        row["contractual"] + row["overpayment"] + row["lump"] + row["difference"], 2
    )


# ---------------------------------------------------------------------------
# Posting order, modelling horizon and payment convention
# ---------------------------------------------------------------------------

def test_posting_order_changes_the_same_day_event_balances_not_the_closing_balance():
    """post_then_debit posts interest onto the pre-debit balance; the rest is pinned as-is.

    Finance note: with the payment and the interest posting on the same day
    (month-end), the order decides which balance each event records: under
    debit_then_post the interest is added after the debit, under post_then_debit
    before it. The reported month-end balance is the last event in the log's
    kind order, so it is the interest snapshot: the closing balance under
    debit_then_post, the pre-debit balance under post_then_debit. The default
    order still clears the loan at zero; under post_then_debit the final month's
    interest lands before the debit, so the payment sized for the debit-first
    order leaves a small residual. That branch is not used by any sample, so it
    is pinned as observed rather than changed.
    """
    day = date(2024, 1, 31)
    debit_first, _, events_debit = run_engine(_legacy_inputs(), _empty_actuals())
    post_first, _, events_post = run_engine(
        _legacy_inputs(posting_order="post_then_debit"), _empty_actuals()
    )

    def interest_balance(events: pd.DataFrame) -> float:
        hit = events.loc[(events["date"] == day) & (events["kind"] == "Interest")]
        assert len(hit) == 1, "expected exactly one interest posting on the payment day"
        return float(hit.iloc[0]["balance"])

    def final_payment_balance(events: pd.DataFrame) -> float:
        pays = events.loc[events["kind"] == "Payment"].sort_values("date")
        return float(pays.iloc[-1]["balance"])

    # Under post_then_debit the interest event records the pre-debit balance, so
    # it is strictly higher than under debit_then_post.
    assert interest_balance(events_post) > interest_balance(events_debit)
    # The default order clears the loan at zero; the post-then-debit order leaves
    # the stated residual (the trim only fires on an overshoot).
    assert final_payment_balance(events_debit) == 0.0
    assert final_payment_balance(events_post) == 2.09
    # The reported month-end balance is the interest event's recorded snapshot.
    assert _month_row(debit_first, 202401)["model_eom_balance"] == interest_balance(events_debit)
    assert _month_row(post_first, 202401)["model_eom_balance"] == interest_balance(events_post)


def test_derive_modelling_end_falls_back_to_the_contractual_term():
    """With no explicit horizon the modelling end is the first of the month after the term."""
    assert derive_modelling_end(_legacy_inputs()) == date(2025, 1, 5)
    # An explicit modelling.end_date always wins.
    explicit = _legacy_inputs(modelling_end_date=date(2030, 6, 1))
    assert derive_modelling_end(explicit) == date(2030, 6, 1)


def test_payment_convention_falls_back_to_day_clamp_without_a_rule():
    """No profile, or a profile with no rule in force, keeps the safe day-clamp default."""
    class _NoRuleProfile:
        """A profile whose rule_versions all start after the anchor date."""

        def rule_on(self, anchor):
            raise ValueError("no rule version effective on or before the anchor")

    inputs = load_inputs(PROPERTY_A_INPUTS)
    anchor = date(2024, 5, 5)
    assert _payment_convention_on(inputs.copy(profile=None), anchor) == CONVENTION_DAY_CLAMP
    assert _payment_convention_on(inputs.copy(profile=_NoRuleProfile()), anchor) == CONVENTION_DAY_CLAMP


# ---------------------------------------------------------------------------
# Contract lookup and the payment helper
# ---------------------------------------------------------------------------

def test_contract_index_resolves_the_contract_in_effect():
    """The index answers 'which contract applies in model month N' from precomputed starts."""
    inputs = load_inputs(PROPERTY_A_INPUTS)
    index = _ContractIndex(inputs)
    assert index.has_contracts is True
    assert index.for_month(1) is inputs.contracts[0]

    second_start = month_index(inputs.drawdown_date, inputs.contracts[1].start_date)
    assert second_start in index.start_months
    assert index.for_month(second_start) is inputs.contracts[1]
    assert index.for_month(second_start - 1) is inputs.contracts[0]

    # A legacy file with no contracts has no contract in effect.
    empty_index = _ContractIndex(inputs.copy(contracts=[]))
    assert empty_index.has_contracts is False
    assert empty_index.for_month(1) is None


def test_payment_for_month_reads_instalment_then_refix_then_carry_forward():
    """The scheduled payment prefers a stated instalment, then a refix PMT, then the last base.

    Finance note: a contract that states an instalment carries it; at a refix
    with no stated instalment a RecalculatePayment loan recomputes the PMT over
    the remaining term; otherwise the last base payment carries forward.
    """
    inputs = load_inputs(PROPERTY_A_INPUTS)
    first_contract = inputs.contracts[0]
    second_contract = inputs.contracts[1]
    assert second_contract.instalment is None  # the sample's second contract leaves it to the PMT
    no_months = pd.DataFrame()

    # First payment month uses the known first payment.
    first_payment_month = month_index(inputs.drawdown_date, inputs.first_payment_date)
    assert payment_for_month(
        inputs, first_payment_month, 0.0365, 495000.0, no_months, 123.0
    ) == inputs.known_first_payment

    # A contract that states an instalment pins the payment for its months.
    assert payment_for_month(
        inputs, first_payment_month + 1, 0.0365, 490000.0, no_months, 123.0
    ) == first_contract.instalment

    second_start = month_index(inputs.drawdown_date, second_contract.start_date)
    # At the refix, RecalculatePayment recomputes the PMT over the remaining term.
    expected = pmt(0.0475 / 12.0, inputs.total_term_months - (second_start - 1), 350000.0)
    assert payment_for_month(
        inputs, second_start, 0.0475, 350000.0, no_months, 2123.44
    ) == expected

    # Between refixes the last base payment carries forward.
    assert payment_for_month(
        inputs, second_start + 1, 0.0475, 350000.0, no_months, 2123.44
    ) == 2123.44

    # Under TermReduction the refix does not recalculate; the last payment carries.
    term_reduction = inputs.copy(strategy_at_refix="TermReduction")
    assert payment_for_month(
        term_reduction, second_start, 0.0475, 350000.0, no_months, 2123.44
    ) == 2123.44


