# src/engine/months.py
"""Monthly scaffolding: rate lookup, modelling horizon and the month table.

Finance-readable summary
------------------------
Prepares the calendar backbone the daily simulation walks: how far the
projection runs, one row per calendar month from drawdown to that horizon, which
annual rate applies in each month, and what the bank actually did in each month
(its payment and interest postings, plus any standing overpayment). It decides
no money itself; it hands the daily loop a clean, pre-digested view of each
month, including the projected payment date with the lender profile's
payment-date convention applied to it.

Technical summary
-----------------
``build_rate_lookup`` (legacy rate blocks), ``rate_lookup_for`` (contracts,
falling back to rate blocks), ``derive_modelling_end``, ``month_span``,
``_payment_convention_on`` and ``month_tables``. Depends on helpers, schema and
calendar_ie only; ``monthly`` re-exports these names so existing imports work.
"""

from __future__ import annotations

from datetime import date
from typing import Dict, List, Tuple

import pandas as pd

from .calendar_ie import CONVENTION_DAY_CLAMP, adjust_for_convention
from .helpers import clamp_day, ensure_date, eom, month_index, ym_int
from .schema import Inputs, RateBlock

__all__ = [
    "build_rate_lookup",
    "rate_lookup_for",
    "derive_modelling_end",
    "month_span",
    "month_tables",
    "_payment_convention_on",
    "_contract_month_ranges",
]


def build_rate_lookup(blocks: List[RateBlock]):
    """Return a callable mapping model month numbers to annual rates.

    Finance note: the loan's rate changes at refix dates. This turns the list of
    rate blocks into a quick "what rate applies in month N?" lookup that drives
    daily interest.

    Phase 10 / S2: retained unchanged as the legacy fallback. ``rate_lookup_for``
    is the going-forward entry point; it calls this only for files that carry no
    contracts (the still-legacy Property B/C samples).
    """
    def rate_of_month(m: int) -> float:
        for rb in blocks:
            if rb.start_month <= m <= rb.end_month:
                return rb.annual_rate
        return blocks[-1].annual_rate
    return rate_of_month


def _contract_month_ranges(inputs: Inputs) -> List[Tuple[int, int, float]]:
    """Convert each contract's date span to a ``(start_month, end_month, rate)``.

    Finance note: the engine counts months from drawdown (month 1 = the drawdown
    month), so a contract's start_date/end_date become 1-based model months and
    the date-based contracts reproduce the month-number rate windows exactly. An
    open-ended contract (no end_date) runs to a large sentinel month, so the
    final contract's rate applies to every remaining month, just as the last
    rate_block did.
    """
    ranges: List[Tuple[int, int, float]] = []
    for c in inputs.contracts:
        start_month = month_index(inputs.drawdown_date, c.start_date)
        end_month = month_index(inputs.drawdown_date, c.end_date) if c.end_date else 10 ** 6
        ranges.append((start_month, end_month, float(c.rate)))
    return ranges


def rate_lookup_for(inputs: Inputs):
    """Return a callable mapping model month numbers to annual rates.

    Finance note: the rate path is now contract-driven. Each contract's date
    span becomes a model-month window, giving the same "what rate applies in
    month N?" lookup the legacy rate_blocks provided. A file with no contracts
    (the still-legacy Property B/C samples) falls back to the rate_blocks path,
    so those runs stay byte-identical.
    """
    if inputs.contracts:
        ranges = _contract_month_ranges(inputs)
        last_rate = float(inputs.contracts[-1].rate)

        def rate_of_month(m: int) -> float:
            for start_month, end_month, rate in ranges:
                if start_month <= m <= end_month:
                    return rate
            return last_rate
        return rate_of_month
    return build_rate_lookup(inputs.rate_blocks)


def derive_modelling_end(inputs: Inputs) -> date:
    """Return the last date to simulate based on inputs and optional overrides.

    Finance note: this sets how far into the future the projection runs. It
    honours an explicit modelling end date, otherwise it falls back to the
    contractual end of term.
    """
    if inputs.modelling_end_date:
        return inputs.modelling_end_date
    y = inputs.drawdown_date.year + (inputs.drawdown_date.month - 1 + inputs.total_term_months) // 12
    m = (inputs.drawdown_date.month - 1 + inputs.total_term_months) % 12 + 1
    return date(y, m, 5)


def month_span(start: date, end: date) -> List[date]:
    """Return a list of first-of-month dates between ``start`` and ``end``.

    Finance note: this is the calendar backbone of the schedule, one entry per
    month from drawdown to the modelling horizon, so every month gets a row even
    when nothing happened in it.
    """
    out: List[date] = []
    cur = date(start.year, start.month, 1)
    lim = date(end.year, end.month, 1)
    while cur <= lim:
        out.append(cur)
        cur = date(cur.year + (cur.month // 12), (cur.month % 12) + 1, 1)
    return out


def _payment_convention_on(inputs: Inputs, anchor: date) -> str:
    """Return the payment-date convention in force on ``anchor``.

    Finance note: the convention is a lender-profile rule (LP3/LP7): resolve
    the rule version in force on the scheduled date and read its
    payment_date_convention. A file with no resolved profile (legacy Property
    B/C, or any file without a lender key) falls back to 'day_clamp', the
    engine's historical behaviour, so only a profile that states
    modified_following moves any date.
    """
    profile = getattr(inputs, "profile", None)
    if profile is None:
        return CONVENTION_DAY_CLAMP
    try:
        return profile.rule_on(anchor).payment_date_convention
    except ValueError:
        # No rule version on or before the anchor: keep the safe default.
        return CONVENTION_DAY_CLAMP


def month_tables(inputs: Inputs, actuals: pd.DataFrame) -> pd.DataFrame:
    """Build a per-month summary table consumed by the daily engine.

    Finance note: this lines up each calendar month with the bank's payment and
    interest activity (and any standing overpayments), giving the day-by-day
    simulation a clean, pre-digested view of what should happen each month.

    The table distils raw bank activity into the bare minimum metadata the
    simulation needs.  Deriving this table up-front keeps the inner daily loop
    simple and fast.
    """
    end = derive_modelling_end(inputs)
    mstarts = month_span(inputs.drawdown_date, end)
    g = actuals.groupby("ym", dropna=False)

    # Expand standing extras into {month_num: amount}. Phase 10 / S2: the agreed
    # recurring overpayment now rides on each contract's standing_overpayment (a
    # date window). Its start_date/end_date are converted to model months and
    # expanded monthly, matching the legacy overpay_rules expansion exactly (an
    # open-ended window runs to the end of term). A file with no contracts
    # (Property B/C samples until their data is converted) falls back to the
    # legacy overpay_rules path, so those runs stay byte-identical.
    recurring_by_month: Dict[int, float] = {}
    if inputs.contracts:
        for c in inputs.contracts:
            so = c.standing_overpayment
            if so is None:
                continue
            s = month_index(inputs.drawdown_date, so.start_date)
            endm = month_index(inputs.drawdown_date, so.end_date) if so.end_date else None
            amt = float(so.amount)
            i = max(1, s)
            while i <= inputs.total_term_months and (endm is None or i <= endm):
                recurring_by_month[i] = recurring_by_month.get(i, 0.0) + amt
                i += 1
    else:
        for rule in inputs.overpay_rules:
            s = int(rule["start_month"])
            amt = float(rule["amount"])
            endm = rule.get("end_month", None)
            rep = str(rule.get("repeat", "monthly")).lower()
            if rep == "monthly":
                i = s
                while i <= inputs.total_term_months and (endm is None or i <= int(endm)):
                    recurring_by_month[i] = recurring_by_month.get(i, 0.0) + amt
                    i += 1
            else:
                recurring_by_month[s] = recurring_by_month.get(s, 0.0) + amt

    rows = []
    for ms in mstarts:
        ym = ym_int(ms)
        mnum = month_index(inputs.drawdown_date, ms)
        eom_d = eom(ms)
        grp = g.get_group(ym) if ym in g.groups else None

        pay_date = None
        pay_total = 0.0
        post_date = None
        post_amt = 0.0

        if grp is not None:
            pays = grp[grp["type"] == "Payment"]
            if not pays.empty:
                pay_date = ensure_date(min(pays["date"]))
                pay_total = float(-pays["amount"].sum())  # input has payments negative
            ints = grp[grp["type"] == "Interest"]
            if not ints.empty:
                post_date = ensure_date(min(ints["date"]))
                post_amt = float(ints["amount"].sum())

        # Default payment date only if no actual payment that month
        def_pay = None
        if ms >= date(inputs.first_payment_date.year, inputs.first_payment_date.month, 1):
            # Phase 10 / S4: clamp to the repayment day, then apply the lender
            # profile's payment-date convention (modified_following) so
            # projected debits land on Irish working days. day_clamp (or no
            # profile) preserves the prior behaviour.
            clamped = clamp_day(ms.year, ms.month, inputs.repayment_day_default)
            def_pay = adjust_for_convention(clamped, _payment_convention_on(inputs, clamped))

        rows.append(
            dict(
                month_start=ms,
                eom=eom_d,
                ym=ym,
                month_num=mnum,
                actual_payment_date=pay_date,
                actual_payment_total=pay_total,
                actual_interest_post_date=post_date,
                actual_interest_amount=post_amt,
                default_payment_date=def_pay,
                recurring_extra=recurring_by_month.get(mnum, 0.0),
            )
        )
    return pd.DataFrame(rows)
