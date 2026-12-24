# src/engine/summary.py
"""Headline Summary figures derived from a finished engine run.

Finance-readable summary
------------------------
The Summary sheet a reviewer reads first is assembled from a handful of
"as-of" facts: the latest reconciled bank balance beside the model balance on
the same date, the year-to-date interest and principal posted so far, the next
scheduled payment, the rate and overpayment-cap position in force, and the
property value and loan-to-value. This module derives those facts from the
finished monthly schedule, reconcile table and daily event log. It runs no
simulation and changes no number.

Technical summary
-----------------
``SummaryFacts`` holds the derived scalars. ``derive_summary_facts`` computes
them (preferring a newer portal snapshot declared in the raw config when one
exists), and ``build_summary_rows`` turns them into the (label, value) rows plus
the money / percent / date key sets the Summary sheet formats by.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Optional

import pandas as pd

from .helpers import ensure_date, growth_to_decimal
from .report import compute_portal_style_metrics
from .schema import Inputs


@dataclass
class SummaryFacts:
    """The as-of scalars the Summary sheet is built from."""

    asof_date: Optional[date] = None
    bank_bal: Optional[float] = None
    model_bal_same: Optional[float] = None
    diff_bal: Optional[float] = None
    ytd_interest: Optional[float] = None
    ytd_principal: Optional[float] = None
    next_pay_date: Optional[date] = None
    next_pay_amt: Optional[float] = None
    cur_rate: Optional[float] = None
    cap_allowance: Optional[float] = None
    cap_headroom: Optional[float] = None
    cap_flag: Optional[str] = None
    prop_val: Optional[float] = None
    ltv: Optional[float] = None


def derive_summary_facts(
    inputs: Inputs,
    monthly: pd.DataFrame,
    reconcile: pd.DataFrame,
    events: pd.DataFrame,
    raw_cfg: dict,
) -> SummaryFacts:
    """Derive the as-of facts behind the Summary sheet.

    Finance note: the "as-of" date is the newest reconciled bank actual, unless
    the config declares a later portal snapshot, in which case that snapshot
    wins and the model's own portal-style balance is used for the comparison.
    Everything else (year-to-date interest and principal, the next scheduled
    payment, the rate and overpayment-cap position in force, and the property
    value and LTV) is read for that one date, so the whole Summary sheet
    describes a single point in time.
    """
    facts = SummaryFacts()

    # ---- Derive "as-of" and quick summary stats for the Summary sheet
    rec_non_na = (
        reconcile.dropna(subset=["model_balance"]) if "model_balance" in reconcile.columns else reconcile.copy()
    )
    facts.asof_date = rec_non_na["bank_date"].max() if not rec_non_na.empty else None

    if facts.asof_date is not None and "bank_running_balance" in rec_non_na.columns:
        bank_row = rec_non_na.loc[rec_non_na["bank_date"] == facts.asof_date]
        if not bank_row.empty:
            facts.bank_bal = float(bank_row["bank_running_balance"].iloc[-1])
            facts.model_bal_same = (
                float(bank_row["model_balance"].iloc[-1]) if "model_balance" in bank_row.columns else None
            )
            if facts.model_bal_same is not None:
                facts.diff_bal = facts.model_bal_same - facts.bank_bal

    # Optional: prefer a newer portal snapshot if present
    snaps = (raw_cfg.get("reconcile") or {}).get("snapshots") or []
    if snaps:
        latest = max(snaps, key=lambda s: ensure_date(s["date"]))
        snap_dt = ensure_date(latest["date"])
        if facts.asof_date is None or snap_dt > facts.asof_date:
            facts.asof_date = snap_dt
            facts.bank_bal = float(latest["balance"])
            portal_metrics = compute_portal_style_metrics(facts.asof_date, inputs, events, monthly)
            facts.model_bal_same = portal_metrics.get("principal_excl_unposted")
            facts.diff_bal = (
                (facts.model_bal_same - facts.bank_bal) if (facts.model_bal_same is not None) else None
            )

    asof_date = facts.asof_date

    # YTD (calendar-year posting)
    if asof_date is not None and "posting_date" in monthly.columns:
        md = monthly.copy()
        md["posting_date"] = pd.to_datetime(md["posting_date"])
        cond = (md["posting_date"].dt.year == pd.Timestamp(asof_date).year) & (
            md["posting_date"] <= pd.Timestamp(asof_date)
        )
        facts.ytd_interest = float(md.loc[cond, "interest_used"].sum())
        facts.ytd_principal = float(md.loc[cond, "principal_paid"].sum())

    # Next scheduled payment (from the event log)
    if asof_date is not None:
        future_pays = events[(events["kind"] == "Payment") & (events["date"] > asof_date)]
        if not future_pays.empty:
            row = future_pays.sort_values("date").iloc[0]
            facts.next_pay_date = row["date"]
            facts.next_pay_amt = float(row["amount"])

    # Current annual rate at as-of
    if asof_date is not None and "ym" in monthly.columns and "annual_rate" in monthly.columns:
        ym_key = int(pd.Timestamp(asof_date).year * 100 + pd.Timestamp(asof_date).month)
        hit = monthly.loc[monthly["ym"] == ym_key]
        if not hit.empty:
            facts.cur_rate = float(hit.iloc[0]["annual_rate"])

    # Overpayment-cap position for the as-of month. Allowance, headroom and the
    # flag are per-period values, so they are read from that month's row (the
    # same row the current rate comes from) rather than summed.
    if asof_date is not None and "ym" in monthly.columns:
        cap_ym_key = int(pd.Timestamp(asof_date).year * 100 + pd.Timestamp(asof_date).month)
        cap_hit = monthly.loc[monthly["ym"] == cap_ym_key]
        if not cap_hit.empty:
            cap_row = cap_hit.iloc[0]
            # Each column is guarded so a schedule built before the cap columns
            # existed degrades to a blank Summary row rather than crashing.
            if "overpayment_cap_allowance_eur" in cap_row.index and pd.notna(
                cap_row["overpayment_cap_allowance_eur"]
            ):
                facts.cap_allowance = float(cap_row["overpayment_cap_allowance_eur"])
            if "overpayment_cap_headroom_eur" in cap_row.index and pd.notna(
                cap_row["overpayment_cap_headroom_eur"]
            ):
                facts.cap_headroom = float(cap_row["overpayment_cap_headroom_eur"])
            if "overpayment_cap_flag" in cap_row.index and pd.notna(cap_row["overpayment_cap_flag"]):
                facts.cap_flag = str(cap_row["overpayment_cap_flag"])

    # Property value path (growth normalised through the shared helper so the
    # summary uses the same whole-percent-vs-decimal rule as the engine).
    try:
        growth = growth_to_decimal(inputs.property_growth_pa)
        if asof_date is not None:
            m_since = (pd.Timestamp(asof_date).year - inputs.drawdown_date.year) * 12 + (
                pd.Timestamp(asof_date).month - inputs.drawdown_date.month
            )
            facts.prop_val = float(inputs.property_price * ((1.0 + growth) ** (m_since / 12.0)))
            if facts.bank_bal is not None and facts.prop_val > 0:
                facts.ltv = facts.bank_bal / facts.prop_val
    except Exception:
        pass

    return facts


def build_summary_rows(inputs: Inputs, monthly: pd.DataFrame, events: pd.DataFrame, facts: SummaryFacts):
    """Return the Summary sheet rows plus the key sets that decide their formats.

    Finance note: the headline sheet shows how the total paid divides into the
    contractual amount, the agreed overpayment, any lump, and the unattributed
    difference, plus the portal-style principal and year-to-date interest a
    lender's online portal would show on the as-of date. All of these are
    presentation totals read from figures already computed; none is a new
    engine figure.
    """
    portal = (
        compute_portal_style_metrics(facts.asof_date, inputs, events, monthly)
        if facts.asof_date
        else {"principal_excl_unposted": None, "ytd_interest_portal": None}
    )

    def _column_total(df, col):
        """Return a monthly column's sum as a float, or None if absent."""
        return float(df[col].sum()) if col in df.columns else None

    total_contractual = _column_total(monthly, "contractual")
    total_overpayment = _column_total(monthly, "overpayment")
    total_lump = _column_total(monthly, "lump")
    total_difference = _column_total(monthly, "difference")

    rows = [
        ("As of date (latest bank actual)", facts.asof_date),
        ("Bank running balance (as-of)", facts.bank_bal),
        ("Model balance same date", facts.model_bal_same),
        ("Difference (model - bank)", facts.diff_bal),
        ("Current annual rate", facts.cur_rate),
        ("Next payment date", facts.next_pay_date),
        ("Next payment amount", facts.next_pay_amt),
        ("YTD interest (posted only)", facts.ytd_interest),
        ("YTD principal (posted only)", facts.ytd_principal),
        ("Total contractual paid", total_contractual),
        ("Total overpayment", total_overpayment),
        ("Total lump", total_lump),
        ("Total difference (unattributed)", total_difference),
        ("Overpayment cap allowance (as-of)", facts.cap_allowance),
        ("Overpayment cap headroom (as-of)", facts.cap_headroom),
        ("Overpayment cap status (as-of)", facts.cap_flag),
        ("Portal-style principal (excl. unposted interest)", portal["principal_excl_unposted"]),
        ("Portal YTD interest (posted + accrual to yesterday)", portal["ytd_interest_portal"]),
        ("Property value (as-of)", facts.prop_val),
        ("LTV (as-of)", facts.ltv),
    ]

    # Money cells get the currency mask; the cap status and the as-of text are
    # not money, and percent/date cells keep their fixed masks.
    money_keys = {
        "Bank running balance (as-of)",
        "Model balance same date",
        "Difference (model - bank)",
        "Next payment amount",
        "Property value (as-of)",
        "Portal-style principal (excl. unposted interest)",
        "Portal YTD interest (posted + accrual to yesterday)",
        "Total contractual paid",
        "Total overpayment",
        "Total lump",
        "Total difference (unattributed)",
        "Overpayment cap allowance (as-of)",
        "Overpayment cap headroom (as-of)",
    }
    pct_keys = {"LTV (as-of)", "Current annual rate"}
    date_keys = {"As of date (latest bank actual)", "Next payment date"}
    return rows, money_keys, pct_keys, date_keys


