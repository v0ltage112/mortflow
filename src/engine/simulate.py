# src/engine/simulate.py
"""Scheduled-payment helper and the core daily mortgage simulation.

Finance-readable summary
------------------------
This module is the simulation engine. ``run_engine`` is now a thin
orchestrator: it runs the day-by-day walk of the loan, then hands the raw
results to the monthly, valuation, and reconcile helpers to build the tables
the business reports on (the daily event log, the monthly schedule with
interest, principal, balances and LTV, and the bank-versus-model reconcile).
The day-by-day walk itself lives in ``_simulate_daily`` so a reader can follow
the simulation and the reporting steps separately.

Technical summary
-----------------
Holds the scheduled-payment helper (``payment_for_month``), the daily simulator
(``_simulate_daily``) with its explicit result contract (``DailyRunResult``),
and the public entry point (``run_engine``). Monthly scaffolding and schedule
assembly live in ``monthly.py``; property valuation in ``valuation.py``; the
model-vs-bank reconcile in ``reconcile.py``. ``run_engine`` calls
``_simulate_daily`` and then those helpers in fixed order, returning the same
``(monthly, reconcile, events_df)`` tuple, in the same order and with the same
columns, as before.

Phase 5 / S5 note: ``run_engine`` was thinned into an orchestrator and the
daily loop (plus its setup) was extracted into ``_simulate_daily`` returning a
``DailyRunResult``. Pure relocation: the daily accrual, the pre/post-debit
interest posting order, the Payment/Extra/Lump debit application, and the
final-payment trim are byte-for-byte the same lines, only moved. No behaviour
change; the golden master and the S1 characterization test stay green.

Phase 7 / S2 note: an additive contractual-baseline column is computed here.
On each payment day the loop records the contractual instalment agreed for that
month into a new ``month_contractual`` collector: the agreed ladder amount
(from the Phase 7 / S1 schema) where the bank has confirmed a step, otherwise
the model's projected scheduled payment (the same ``payment_for_month`` value
the engine already uses). This is strictly read-only with respect to the loan
maths: it never touches the balance, the debit applied, the carried-forward
base payment, or the interest posting, so every existing figure (total paid,
interest, principal, balance, payoff) stays byte-identical to v1.7.0. The value
is threaded through ``DailyRunResult`` to ``build_monthly_schedule``, which
emits it as the new ``contractual_payment`` monthly column.

Phase 10 / S2 note: the rate path and the instalment are repointed onto the
date-based contracts model. ``_simulate_daily`` now takes its rate lookup from
``rate_lookup_for(inputs)``, and ``payment_for_month`` reads the contract in
effect: a contract that states an ``instalment`` carries it, and a refix (a new
contract start month) with no stated instalment recomputes the PMT over the
remaining term, exactly as the retired rate-block refix did. The
contractual-baseline capture prefers the in-effect contract's stated
instalment. Every branch keeps a legacy fallback (rate_blocks,
known_first_payment, and the contractual_ladder) for files with no contracts,
so the still-legacy Property B/C samples are unchanged and Property A's schedule
is byte-identical to the pre-migration model.

Phase 12 / S1 note: the daily loop now also captures the per-payment BOI
overpayment-cap allowance in euro. On each payment day it resolves
``overpayment_cap_for_contract(inputs.profile, contract_in_effect)`` (the Phase
10 reference-only resolver: max(percent * instalment, floor_eur) under the rule
in force on the contract start_date) into a new ``month_cap_allowance``
collector, threaded through ``DailyRunResult`` to ``build_monthly_schedule``,
which emits it as the additive ``overpayment_cap_allowance_eur`` monthly column.
This is read-only with respect to the loan maths: it never touches the balance,
the debit applied, the carried-forward base payment, or the interest posting, so
every existing figure stays byte-identical to v2.1.0. The allowance follows the
active contract, so it steps at a refix (Property B B2 -> B3). A month with no
resolvable allowance (no profile, no stated instalment, or no cap rule in force)
records None, kept distinct from a real zero. The new column shifts the golden
fixtures by exactly that one column, re-baselined at S3.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from .helpers import (
    day_count_divisor,
    ensure_date,
    eom,
    month_index,
    pmt,
    ym_int,
)
from .schema import Inputs, overpayment_cap_for_contract
from .valuation import effective_value_blocks, property_value_on
from .monthly import (
    rate_lookup_for,
    derive_modelling_end,
    month_tables,
    build_monthly_schedule,
)
from .reconcile import build_reconcile


# =====================================================================
# Engine (daily simulation)
# =====================================================================

class _ContractIndex:
    """Precomputed contract lookup for the daily walk and the payment helper.

    Finance note: contracts are time-ordered (sorted by start_date in the
    loader), so the contract in force in a model month is the last one whose
    start month has been reached by that month. This object settles each
    contract's model month once per run so the question can be asked on every
    payment day without re-measuring dates.

    Technical note: replaces the per-call ``month_index`` walk over the contract
    list and the per-call rebuild of the contract start-month set. ``for_month``
    reproduces the original scan exactly; a loan with no contracts answers None,
    which is the signal to use the rate_blocks fallback.
    """

    __slots__ = ("_start_months", "_contracts", "start_months", "has_contracts")

    def __init__(self, inputs: Inputs):
        drawdown = inputs.drawdown_date
        pairs = [(month_index(drawdown, c.start_date), c) for c in (inputs.contracts or [])]
        self._start_months = tuple(month for month, _ in pairs)
        self._contracts = tuple(contract for _, contract in pairs)
        # The 1-based model months on which a contract starts. A start after the
        # first is a refix, where a RecalculatePayment loan recomputes its
        # instalment over the remaining term.
        self.start_months = frozenset(self._start_months)
        self.has_contracts = bool(self._contracts)

    def for_month(self, mnum: int) -> Optional[object]:
        """Return the contract in effect for a 1-based model month, or None."""
        if not self.has_contracts:
            return None
        chosen = self._contracts[0]
        for start_month, contract in zip(self._start_months, self._contracts):
            if start_month <= mnum:
                chosen = contract
            else:
                break
        return chosen


def _contract_for_month(inputs: Inputs, mnum: int) -> Optional[object]:
    """Return the contract in effect for a 1-based model month, or None.

    Finance note: returns the contract in force in this model month, or None
    when the loan carries no contracts (a legacy file), which is the signal to
    use the rate_blocks fallback. Builds a one-off index; the daily loop reuses
    a single ``_ContractIndex`` instead of calling this per month.
    """
    return _ContractIndex(inputs).for_month(mnum)


def _contract_start_months(inputs: Inputs) -> set:
    """Return the set of 1-based model months on which a contract starts.

    Finance note: a contract start after the first is a refix, the point at
    which a RecalculatePayment loan recomputes its instalment over the remaining
    term. This mirrors the retired "is this a rate-block start month?" test.
    """
    return set(_ContractIndex(inputs).start_months)


def payment_for_month(
    inputs: Inputs,
    mnum: int,
    annual_rate: float,
    balance: float,
    months: pd.DataFrame,
    last_known_payment_base: float,
    contract_index: Optional[_ContractIndex] = None,
) -> float:
    """Return the scheduled payment for a model month when none is provided.

    Finance note: in months where the bank statement has no payment line, this
    decides the instalment to assume: the known first payment, the contract's
    stated instalment, a recalculated PMT at a refix, or the last base payment
    carried forward. It sets projected principal and interest in unobserved
    months.

    The logic mimics how lenders adjust standing orders:

    * First payment month uses the known value from the inputs file (the first
      contract's agreed instalment).
    * Within a contract that states an instalment, that agreed instalment is
      carried (a bank-confirmed figure that may differ from a naive PMT).
    * At a refix (a new contract start month) with no stated instalment, and
      only when the strategy is ``RecalculatePayment``, we recompute a PMT using
      the remaining term and current balance.
    * Otherwise the last known *base* payment (excluding recurring extras) is
      carried forward.

    A file with no contracts falls back to the original month-number rate-block
    logic, so the still-legacy samples are unchanged. ``contract_index`` lets the
    daily loop pass its own precomputed lookup; omitted, one is built here.
    """
    if mnum == month_index(inputs.drawdown_date, inputs.first_payment_date):
        return inputs.known_first_payment

    if inputs.contracts:
        index = contract_index if contract_index is not None else _ContractIndex(inputs)
        contract = index.for_month(mnum)
        # A contract that states an instalment pins the payment for its months.
        if contract is not None and contract.instalment is not None:
            return contract.instalment
        # No stated instalment: recompute the PMT at a refix (a new contract
        # boundary) under RecalculatePayment, exactly as the legacy rate-block
        # refix did; otherwise carry the last base payment forward.
        if inputs.strategy_at_refix == "RecalculatePayment" and mnum in index.start_months:
            remaining = max(0, inputs.total_term_months - (mnum - 1))
            return pmt(annual_rate / 12.0, remaining, balance)
        return last_known_payment_base

    # Legacy fallback (files with no contracts): unchanged month-number logic.
    is_block_start = any((mnum == rb.start_month) for rb in inputs.rate_blocks)
    if inputs.strategy_at_refix == "RecalculatePayment" and is_block_start:
        remaining = max(0, inputs.total_term_months - (mnum - 1))
        return pmt(annual_rate / 12.0, remaining, balance)

    return last_known_payment_base


def _ladder_amount_for_month(inputs: Inputs, mnum: int) -> Optional[float]:
    """Return the agreed contractual instalment in effect for a model month.

    Finance note: walks the agreed contractual ladder (the drawdown instalment,
    then each refix the bank has confirmed) and returns the most recent agreed
    amount that has taken effect by this month. Returns ``None`` when no agreed
    step applies yet, which is the signal for the caller to fall back to the
    projected model payment. On its own this reads the agreed terms only and
    changes no modelled figure.

    Phase 10 / S2: retained as the legacy fallback for files with no contracts;
    a contracts file sources its agreed instalment from the contract in effect
    instead (see the contractual-baseline block below).

    Technical note: ``inputs.contractual_ladder`` is sorted ascending by
    ``start_month`` in the schema loader, so the last step whose ``start_month``
    is not in the future is the one in effect; the loop stops at the first
    future step.
    """
    agreed: Optional[float] = None
    for step in inputs.contractual_ladder:
        if step.start_month <= mnum:
            agreed = step.amount          # a later confirmed step overrides an earlier one
        else:
            break                          # ladder is time-sorted; no later step applies yet
    return agreed


@dataclass
class DailyRunResult:
    """Raw output of the daily simulation loop, before any reporting tables.

    Finance note: this is the loan's day-by-day walk handed back before the
    monthly schedule, the LTV columns, or the bank reconcile are built. It
    carries the per-day event log and the per-month money totals those reports
    are assembled from, with nothing pre-aggregated yet.

    Technical note: the explicit contract between ``_simulate_daily`` (the
    producer) and ``run_engine`` (the consumer), so the orchestrator never
    reaches into loop internals. ``months`` is the prepared month table the
    monthly assembly needs; the dicts are the per-``YYYYMM`` collectors the
    loop populates (amounts paid, recurring extras, lump sums, interest used,
    the annual rate applied each month, the Phase 7 / S2 contractual baseline,
    and the Phase 12 / S1 overpayment-cap allowance).

    Phase 7 / S2 adds ``month_contractual``: the agreed (or projected)
    contractual instalment recorded per ``YYYYMM`` on each payment day, used to
    build the additive ``contractual_payment`` monthly column.

    Phase 12 / S1 adds ``month_cap_allowance``: the per-payment BOI
    overpayment-cap allowance in euro recorded per ``YYYYMM`` on each payment
    day (or None where unresolvable), used to build the additive
    ``overpayment_cap_allowance_eur`` monthly column.
    """
    months: pd.DataFrame
    events: List[Dict]
    month_paid: Dict[int, float]
    month_extras: Dict[int, float]
    month_lumps: Dict[int, float]
    month_interest_used: Dict[int, float]
    month_rate: Dict[int, float]
    month_contractual: Dict[int, float]
    month_cap_allowance: Dict[int, Optional[float]]


@dataclass(frozen=True)
class _MonthContext:
    """Plain-Python view of one prepared month row, read by the daily loop.

    Finance note: the day-by-day walk asks the same few questions about the
    current month on every single day - is today the payment day, did the bank
    pay this month, what is the standing extra, when does interest post. This
    object answers all of them once, up front, with ordinary Python values.

    Technical note: the daily loop used to read those fields straight off a
    pandas ``Series`` row (``mrow.recurring_extra`` and friends). Attribute
    access on a Series goes through pandas' dtype lookups on every call, which
    dominated the simulation's runtime. Every value here is the same value the
    Series held; the prepared months DataFrame is unchanged and still travels
    to the schedule assembly inside ``DailyRunResult``.
    """

    ym: int
    month_num: int
    pay_date: Optional[date]
    has_actual_payment: bool
    actual_payment_total: float
    recurring_extra: float
    actual_interest_post_date: Optional[date]
    actual_interest_amount: float
    eom_date: date


def _build_month_context(months: pd.DataFrame) -> Dict[int, _MonthContext]:
    """Return the per-``YYYYMM`` plain-Python month rows for the daily loop.

    Finance note: converts each prepared month row into fixed, ready-to-use
    facts (the payment date, whether the bank paid, the standing extra, and the
    interest posting date and amount) so the day-by-day walk never re-reads or
    re-coerces the same month data.

    Technical note: one pass over the rows replaces the per-day pandas Series
    attribute access. ``recurring_extra`` and ``actual_interest_amount`` keep
    the original ``value or 0.0`` coercion so a missing figure still reads as
    zero (and a NaN still reads as NaN). The payment date keeps the original
    precedence: the bank's actual date when present, otherwise the projected
    default date, otherwise none.
    """
    ctx: Dict[int, _MonthContext] = {}
    for rec in months.to_dict("records"):
        ym = int(rec["ym"])
        actual_pay = rec.get("actual_payment_date")
        default_pay = rec.get("default_payment_date")
        if pd.notna(actual_pay):
            pay_date = ensure_date(actual_pay)
        elif pd.notna(default_pay):
            pay_date = ensure_date(default_pay)
        else:
            pay_date = None
        post_raw = rec.get("actual_interest_post_date")
        post_date = ensure_date(post_raw) if pd.notna(post_raw) else None
        ctx[ym] = _MonthContext(
            ym=ym,
            month_num=int(rec["month_num"]),
            pay_date=pay_date,
            has_actual_payment=bool(rec["actual_payment_total"] > 0),
            actual_payment_total=float(rec["actual_payment_total"]),
            recurring_extra=float(rec["recurring_extra"] or 0.0),
            actual_interest_post_date=post_date,
            actual_interest_amount=float(rec["actual_interest_amount"] or 0.0),
            eom_date=ensure_date(rec["eom"]),
        )
    return ctx


def _simulate_daily(inputs: Inputs, actuals: pd.DataFrame) -> DailyRunResult:
    """Walk the loan day by day, returning the raw event log and month totals.

    Finance note: this is the heart of the model. Starting from the drawdown
    balance it accrues interest every day, applies payments, standing extras and
    lump sums, posts interest on the bank's posting day, and mirrors the bank's
    final-payment trimming so the loan closes at exactly zero. It produces no
    report tables itself; it returns the daily events and the per-month money
    totals that ``run_engine`` then turns into the monthly schedule, LTV
    columns, and reconcile.

    Technical note: the daily mechanics are unchanged from Phase 5 / S5. Phase 7
    / S2 adds a read-only contractual-baseline capture on payment days (see the
    CONTRACTUAL BASELINE block). Phase 10 / S2 sources the rate lookup from
    ``rate_lookup_for`` (contracts, with a rate_blocks fallback) and the
    contractual baseline from the contract in effect (with the ladder fallback).
    Phase 12 / S1 adds a read-only overpayment-cap-allowance capture on payment
    days (see the OVERPAYMENT-CAP ALLOWANCE block). None of these captures
    mutates any simulation state.
    """
    rate_of = rate_lookup_for(inputs)
    months = month_tables(inputs, actuals)

    # ------------------------------------------------------------------
    # Precompute month lookups so the daily loop reads plain Python values
    # instead of pandas rows. The simulation runs for potentially thousands of
    # days and asks each month the same few questions on every one of them, so
    # the answers are settled once here.
    # ------------------------------------------------------------------
    months = months.copy()
    months["pay_date"] = [
        (actual if pd.notna(actual) else default)
        for actual, default in zip(months["actual_payment_date"], months["default_payment_date"])
    ]
    months["has_actual_payment"] = months["actual_payment_total"] > 0
    month_ctx = _build_month_context(months)

    # Contract lookup settled once for the run (model months from drawdown).
    contracts = _ContractIndex(inputs)

    # One-off lump-sum overpayments keyed by exact date for O(1) lookups.
    lumps_by_date = {ensure_date(x["date"]): float(x["amount"]) for x in inputs.lump_sums} if inputs.lump_sums else {}

    # Rolling state of the simulation.
    start = inputs.drawdown_date
    end = derive_modelling_end(inputs)
    balance = float(inputs.principal_at_drawdown)
    accrued = 0.0

    # Base scheduled payment tracker (without standing extras).
    last_known_payment_base = float(inputs.known_first_payment)

    # Merge behaviour for recurring extras versus payments.  Users can ask the
    # model to explicitly separate recurring extras even if the bank merges
    # them into the payment line.
    merge_mode = (inputs.merge_extra_mode or "auto").strip().lower()
    # In actual-payment months: 'auto' behaves like 'true'
    actuals_merge_extras = (merge_mode in {"auto", "true"})
    # In scheduled months: only 'true' merges extras into the Payment
    scheduled_merge_extras = (merge_mode == "true")

    # Per-month collector dictionaries - keyed by ``YYYYMM`` integers.
    month_interest_used: Dict[int, float] = {}
    month_paid: Dict[int, float] = {}
    month_extras: Dict[int, float] = {}
    month_lumps: Dict[int, float] = {}
    month_rate: Dict[int, float] = {}
    # Agreed (or projected) contractual instalment per month. Seeded at zero for
    # every month and populated on payment days. Additive and read-only: it
    # never feeds back into the balance or any conserved total.
    month_contractual: Dict[int, float] = {}
    # Per-payment BOI overpayment-cap allowance in euro, keyed by YYYYMM. Seeded
    # None (not 0.0) so "no allowance resolved" stays distinct from a real zero,
    # and populated on payment days from the contract in effect. Additive and
    # read-only: it never feeds back into the balance or any conserved total.
    month_cap_allowance: Dict[int, Optional[float]] = {}

    # One pass seeds every collector for every prepared month (the loop used to
    # re-walk the month frame once per collector).
    for month in month_ctx.values():
        month_interest_used[month.ym] = 0.0
        month_paid[month.ym] = 0.0
        month_extras[month.ym] = 0.0
        month_lumps[month.ym] = 0.0
        month_rate[month.ym] = rate_of(month.month_num)
        month_contractual[month.ym] = 0.0
        month_cap_allowance[month.ym] = None

    # Event log (only days where something happens).
    events: List[Dict] = []

    # Daily walk ----------------------------------------------------------------
    # The day-count divisor is fixed for the whole run, so it is settled once
    # here rather than recomputed on every simulated day.
    divisor = day_count_divisor(inputs.day_count)
    cur = start
    while cur <= end and balance > 0.01:
        ym = ym_int(cur)
        mrow = month_ctx[ym]
        mnum = mrow.month_num
        annual = month_rate[ym]

        # Accrual for the day ----------------------------------------------------
        daily_rate = annual / divisor
        accrued += balance * daily_rate

        # Snapshot start-of-day principal (excl. unposted interest).
        start_balance_today = balance
        day_events_start_idx = len(events)
        loan_cleared_today = False

        # Values used regardless of whether today is a payment day or not.
        recurring_amt = mrow.recurring_extra
        lump_today = float(lumps_by_date.get(cur, 0.0))
        payment_today = 0.0
        extra_today = 0.0
        base_sched: Optional[float] = None

        is_payment_day = (mrow.pay_date is not None and mrow.pay_date == cur)
        has_actual_payment = mrow.has_actual_payment

        if is_payment_day and has_actual_payment:
            # ACTUAL month: the bank decided the debit; optionally un-merge extras.
            payment_today = mrow.actual_payment_total
            if not actuals_merge_extras and recurring_amt > 0.0:
                # Split bank debit into base + extra, capped by the actual amount
                base = max(0.0, payment_today - recurring_amt)
                extra_today = min(recurring_amt, payment_today)
                payment_today = base
            else:
                extra_today = 0.0

        elif is_payment_day:
            # SCHEDULED month: compute base PMT (no bank line).
            base_sched = payment_for_month(
                inputs, mnum, annual, balance, months, last_known_payment_base, contract_index=contracts
            )
            if scheduled_merge_extras and recurring_amt > 0.0:
                payment_today = base_sched + recurring_amt
                extra_today = 0.0
            else:
                payment_today = base_sched
                extra_today = recurring_amt

        else:
            # Not a payment day; only lumps may occur.
            pass

        # Carry forward ONLY if we computed a new base scheduled payment.
        if base_sched is not None:
            last_known_payment_base = base_sched

        # ---------------- CONTRACTUAL BASELINE (Phase 7 / S2; repointed P10/S2) ----------------
        # On a payment day, record the contractual instalment agreed for this
        # month. Phase 10 / S2: the contract in effect wins where it states an
        # instalment (the agreed figure); otherwise fall back to the legacy
        # ladder (only for no-contract files), then the scheduled PMT just
        # computed, then a projected PMT. This is read-only: it does not change
        # the balance, the debit applied, the carried-forward base, or the
        # interest posting, so no existing monthly figure moves.
        if is_payment_day:
            contract = contracts.for_month(mnum)
            if contract is not None and contract.instalment is not None:
                contractual_today = contract.instalment    # agreed contract instalment
            else:
                # Legacy ladder only applies to files with no contracts.
                agreed_amt = _ladder_amount_for_month(inputs, mnum) if not inputs.contracts else None
                if agreed_amt is not None:
                    contractual_today = agreed_amt          # bank-confirmed agreed instalment (legacy)
                elif base_sched is not None:
                    contractual_today = base_sched          # scheduled month: reuse the PMT just computed
                else:
                    # Actual month with no agreed figure: project the model PMT
                    # using the same pre-debit balance and rate the scheduled
                    # path uses.
                    contractual_today = payment_for_month(
                        inputs, mnum, annual, balance, months, last_known_payment_base, contract_index=contracts
                    )
            month_contractual[ym] = round(contractual_today, 2)

        # ---------------- OVERPAYMENT-CAP ALLOWANCE (Phase 12 / S1) ----------------
        # On a payment day, compute the BOI voluntary-overpayment allowance in
        # euro for the contract in effect: max(percent * instalment, floor_eur)
        # from the lender profile's rule in force on the contract start_date
        # (see schema.overpayment_cap_for_contract). This promotes the Phase 10
        # reference-only resolver to an emitted figure. It is read-only: it never
        # changes the balance, the debit applied, the carried-forward base, or
        # the interest posting, so no existing monthly figure moves. The
        # allowance follows the active contract, so it steps at a refix. None
        # (no profile, no stated instalment, or no cap rule) is preserved as-is
        # so \"unknown\" stays distinct from \"no headroom\".
        if is_payment_day:
            # Reuses the contract resolved for this payment day just above.
            allowance = overpayment_cap_for_contract(inputs.profile, contract)
            month_cap_allowance[ym] = None if allowance is None else round(allowance, 2)

        # Logic to calculate potential interest posting amount
        interest_to_post = 0.0
        should_post_interest = False
        # Interest posts on the bank's posting date when one is known, otherwise
        # at that month's end (resolved once for the month, not per day).
        post_date = mrow.actual_interest_post_date or mrow.eom_date

        if cur == post_date:
            should_post_interest = True
            if mrow.actual_interest_amount > 0:
                interest_to_post = mrow.actual_interest_amount
            else:
                interest_to_post = round(accrued, 2)

        # ---------------- PRE-DEBIT POSTING ----------------
        if inputs.posting_order == "post_then_debit" and should_post_interest:
            balance += interest_to_post
            accrued = 0.0
            month_interest_used[ym] = interest_to_post
            events.append(dict(date=cur, kind="Interest", amount=interest_to_post, balance=round(balance, 2)))
            should_post_interest = False  # Consumed

        # ---------------- DEBITS ----------------
        # Apply debits in the order Payment -> Extra -> Lump to mirror the intent
        # of the inputs and make the later \"trim\" logic deterministic.
        # STRICT ROUNDING: All debits must be 2 decimal places before hitting the balance.
        payment_today = round(payment_today, 2)
        extra_today = round(extra_today, 2)
        lump_today = round(lump_today, 2)

        if payment_today > 0:
            balance -= payment_today
            month_paid[ym] += payment_today
            events.append(dict(date=cur, kind="Payment", amount=payment_today, balance=round(balance, 2)))

        if extra_today > 0:
            balance -= extra_today
            month_extras[ym] += extra_today
            events.append(dict(date=cur, kind="Extra", amount=extra_today, balance=round(balance, 2)))

        if lump_today > 0:
            balance -= lump_today
            month_lumps[ym] += lump_today
            events.append(dict(date=cur, kind="Lump", amount=lump_today, balance=round(balance, 2)))

        # ---- Final-payment trim (bank behaviour) ----
        if balance < -1e-9:
            overshoot = -balance
            # walk today's events backwards: Lump -> Extra -> Payment (reverse of application)
            # CAUTION: If we posted interest first, we DO NOT trim the interest event.
            # We only trim user debits (Payment/Extra/Lump).
            i = len(events) - 1
            while overshoot > 1e-9 and i >= day_events_start_idx:
                ev = events[i]
                if ev["kind"] in {"Payment", "Extra", "Lump"} and ev["amount"] > 0:
                    take = min(overshoot, float(ev["amount"]))
                    new_amt = round(float(ev["amount"]) - take, 2)
                    if ev["kind"] == "Payment":
                        month_paid[ym] -= take
                    elif ev["kind"] == "Extra":
                        month_extras[ym] -= take
                    else:
                        month_lumps[ym] -= take
                    overshoot = round(overshoot - take, 2)

                    if new_amt <= 0.0 + 1e-9:
                        events.pop(i)
                    else:
                        ev["amount"] = new_amt
                i -= 1

            # Recompute balances for today's remaining events from start_balance_today
            # (Note: start_balance_today does not include the interest if it was posted today.
            #  So we must account for that if post_then_debit happened)
            
            # Simple re-run balance calculation for stability:
            b_recalc = start_balance_today
            for j in range(day_events_start_idx, len(events)):
                e = events[j]
                op = 1.0 if e["kind"] == "Interest" else -1.0
                b_recalc += (float(e["amount"]) * op)
                e["balance"] = round(b_recalc, 2)

            balance = max(0.0, b_recalc) # Should be 0.0
            loan_cleared_today = True
            accrued = 0.0  # suppress interest posting later today (if debit-then-post)

        # ---------------- POST-DEBIT POSTING ----------------
        # Interest posting on bank date if present; else EOM.  The posting is
        # suppressed if the loan was cleared earlier today to mimic the bank's
        # behaviour.
        if inputs.posting_order == "debit_then_post" and should_post_interest and not loan_cleared_today:
            balance += interest_to_post
            accrued = 0.0
            month_interest_used[ym] = interest_to_post
            events.append(dict(date=cur, kind="Interest", amount=interest_to_post, balance=round(balance, 2)))

        # Next day --------------------------------------------------------------
        cur += timedelta(days=1)

    # Hand the raw walk back to the orchestrator; no report assembly here.
    return DailyRunResult(
        months=months,
        events=events,
        month_paid=month_paid,
        month_extras=month_extras,
        month_lumps=month_lumps,
        month_interest_used=month_interest_used,
        month_rate=month_rate,
        month_contractual=month_contractual,
        month_cap_allowance=month_cap_allowance,
    )


def run_engine(inputs: Inputs, actuals: pd.DataFrame) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Run the daily simulation, then build the three reporting tables.

    Finance note: this is the public entry point the tools and tests call. It
    runs the day-by-day walk (``_simulate_daily``), then assembles the three
    tables the business reports on: the monthly schedule, the bank-versus-model
    reconcile, and the daily events log with property value and LTV attached.

    The function returns three DataFrames:

    ``monthly``
        Per-month schedule used for reporting and tax computations.

    ``reconcile``
        A join between modelled and bank events that supports audits and
        tolerance checks.

    ``events_df``
        The canonical event log with one row per bank-like transaction
        generated by the engine.

    Technical note: thinned in Phase 5 / S5. The setup and the daily loop now
    live in ``_simulate_daily``; this function consumes its ``DailyRunResult``
    and calls ``build_monthly_schedule``, ``property_value_on``, and
    ``build_reconcile`` in the same order as before. Phase 7 / S2 added the
    additive ``contractual_payment`` column and Phase 12 / S1 the additive
    ``overpayment_cap_allowance_eur`` column, both passed through to the monthly
    assembly; every other returned column is unchanged.
    """
    # Plain-English progress line for troubleshooting (stderr only; never stdout).
    print("[engine.simulate] run_engine: starting daily simulation", file=sys.stderr)

    # Day-by-day walk: events + per-month collectors + the prepared month table.
    sim = _simulate_daily(inputs, actuals)

    # ------------------ Build outputs ------------------

    # Event log DataFrame — stable ordering (Payment, Extra, Lump, Interest).
    if sim.events:
        order = {"Payment": 0, "Extra": 1, "Lump": 2, "Interest": 3}
        events_df = pd.DataFrame(sim.events)
        events_df["__order"] = events_df["kind"].map(order).fillna(99).astype(int)
        events_df = events_df.sort_values(["date", "__order"]).drop(columns="__order")
    else:
        events_df = pd.DataFrame(columns=["date", "kind", "amount", "balance"])

    # The property value curve is settled at most once per run and reused for
    # every event date and every month (it used to be rebuilt for each row).
    value_blocks = None
    try:
        value_blocks = effective_value_blocks(inputs)
    except Exception:
        # Leave it unset: property_value_on then builds per call, and the
        # guards below turn any failure into the same blank columns as before.
        value_blocks = None

    # Per-event property value & LTV after each event
    if not events_df.empty:
        try:
            events_df["property_value"] = events_df["date"].apply(
                lambda d: property_value_on(inputs, ensure_date(d), value_blocks)
            )
            events_df["ltv_after_event"] = events_df["balance"] / events_df["property_value"]
        except Exception:
            events_df["property_value"] = np.nan
            events_df["ltv_after_event"] = np.nan

    # Monthly schedule, posting dates, and EOM balances are assembled in the
    # monthly module.  The per-month collector dicts populated by the daily
    # loop are passed in explicitly so monthly.py never reaches back here. The
    # Phase 7 / S2 contractual collector and the Phase 12 / S1 cap-allowance
    # collector ride along to emit their additive columns.
    monthly = build_monthly_schedule(
        sim.months,
        events_df,
        actuals,
        sim.month_paid,
        sim.month_extras,
        sim.month_lumps,
        sim.month_interest_used,
        sim.month_rate,
        sim.month_contractual,
        sim.month_cap_allowance,
        # Phase 7 / S3: the dedicated tolerance that decides when an actual
        # month is flagged as not reconciling to the agreed split.
        payment_unattributed_ok_abs_eur=inputs.payment_unattributed_ok_abs_eur,
    )

    # Property value (at EOM) and LTVs ----------------------------------------
    try:
        monthly["property_value"] = monthly["month_start"].apply(
            lambda ms: property_value_on(inputs, eom(ensure_date(ms)), value_blocks)
        )
        if "model_eom_balance" in monthly.columns:
            monthly["ltv_model_eom"] = monthly["model_eom_balance"] / monthly["property_value"]
        if "bank_eom_running_balance" in monthly.columns:
            monthly["ltv_bank_eom"] = monthly["bank_eom_running_balance"] / monthly["property_value"]
    except Exception:
        monthly["property_value"] = np.nan
        monthly["ltv_model_eom"] = np.nan
        if "bank_eom_running_balance" in monthly.columns:
            monthly["ltv_bank_eom"] = np.nan

    # Reconcile model vs bank events.  The join, the diff, and the
    # tolerance labels were lifted into reconcile.py in Phase 5 / S4;
    # behaviour is unchanged.
    rec = build_reconcile(events_df, actuals, inputs)

    # Plain-English completion line for troubleshooting (stderr only).
    print(
        f"[engine.simulate] run_engine: built {len(monthly)} monthly rows, "
        f"{len(rec)} reconcile rows, {len(events_df)} events",
        file=sys.stderr,
    )
    return monthly, rec, events_df