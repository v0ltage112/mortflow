# src/engine/resolvers.py
"""Profile-derived overpayment-cap and breakage-charge resolvers.

Finance-readable summary
------------------------
These turn the lender profile's rulebook into per-contract figures: the BOI
voluntary-overpayment allowance in euro for a contract, and the formula
reference for an early-repayment (breakage) charge. Both follow the rule version
in force on the contract's own start date and neither is guessed: when the
inputs needed are absent the result is "unknown", not a made-up number.

Technical summary
-----------------
``resolve_overpayment_cap_allowance`` (max(percent * instalment, floor_eur)
under the rule in force on an anchor date), ``overpayment_cap_for_contract`` (the
same anchored on a contract's start_date), ``BreakageReference`` and
``resolve_breakage_reference``. Depends on helpers, models and profile only.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Optional

from .helpers import ensure_date
from .models import Contract
from .profile import LenderProfile

__all__ = [
    "BreakageReference",
    "resolve_overpayment_cap_allowance",
    "overpayment_cap_for_contract",
    "resolve_breakage_reference",
]


# =====================================================================
# Phase 10 / S3: profile-derived overpayment cap and breakage reference
# =====================================================================
# The scalar overpayment_cap_pct is retired (see the module note). These
# resolvers read the going-forward cap allowance and breakage-charge reference
# from the lender profile. Both are reference-only: no output figure consumes
# them, so the golden master stays byte-identical. They live here, next to the
# schema that carries the resolved profile and contracts, so there is a single
# place that turns the profile rulebook into per-contract figures.


def resolve_overpayment_cap_allowance(
    profile: Optional[LenderProfile],
    instalment: Optional[float],
    anchor: Optional[date],
) -> Optional[float]:
    """Return the per-payment voluntary-overpayment allowance in euro, or None.

    Finance note: the retired scalar cap (the legacy \"10% of the opening balance
    per year\") is replaced by the lender profile's overpayment_cap rule in force
    on ``anchor`` (LP4/LP7). For the BOI-style rule this is
    ``max(percent * monthly instalment, floor_eur)``, assessed per payment. The
    result is a reference figure only; no output number consumes it.

    Returns None when the allowance cannot be resolved: no profile, no anchor,
    no instalment (the allowance is a fraction of the monthly repayment), no cap
    rule in force, or a basis this engine does not model. Returning None rather
    than 0.0 keeps \"unknown\" distinct from \"no headroom\".
    """
    if profile is None or anchor is None or instalment is None:
        return None
    try:
        rule = profile.rule_on(ensure_date(anchor))
    except ValueError:
        # No rule version in force on or before the anchor: treat as unresolved
        # rather than raising, since this is reference-only wiring.
        return None
    cap = rule.overpayment_cap
    if cap is None or cap.basis != "percent_of_monthly_repayment":
        return None
    percent = cap.percent or 0.0
    floor = cap.floor_eur or 0.0
    return max(percent * float(instalment), floor)


def overpayment_cap_for_contract(
    profile: Optional[LenderProfile], contract: Optional[Contract]
) -> Optional[float]:
    """Return the overpayment-cap allowance for one contract, anchored on its start.

    Finance note: LP7 anchors the cap on the contract period, so the allowance
    uses the rule in force on the contract's ``start_date`` applied to that
    contract's monthly ``instalment``. Returns None when the contract states no
    instalment or the profile cannot resolve a rule. Reference-only.
    """
    if contract is None:
        return None
    return resolve_overpayment_cap_allowance(profile, contract.instalment, contract.start_date)


@dataclass
class BreakageReference:
    """A resolved early-repayment-charge reference for a contract (LP5/LP6).

    Finance note: the breakage charge follows the lender's catalogued formula
    (BOI: ``principal_x_rate_differential_x_remaining_years``). The rate
    differential needs two external money-market rates, R% (funding) and R1%
    (deposit), resolved on the breakage-quote date. When the profile carries no
    formula, or those rates are absent on the quote date, the charge is flagged
    ``computable = False`` (\"not computable\") rather than guessed. This is a
    reference only: no output figure consumes it.
    """

    formula: Optional[str]
    computable: bool
    funding_rate: Optional[float] = None   # R%
    deposit_rate: Optional[float] = None   # R1%
    note: str = ""


def resolve_breakage_reference(
    profile: Optional[LenderProfile],
    anchor: Optional[date],
    quote_date: Optional[date] = None,
) -> Optional[BreakageReference]:
    """Return the breakage-formula reference for a contract, or None.

    Finance note: reads the breakage formula from the rule in force on the
    contract ``anchor`` (LP5) and the external R%/R1% money-market rates on the
    breakage ``quote_date`` (LP6). The charge is \"not computable\"
    (``computable = False``) when the profile carries no breakage formula, no
    quote date is supplied, or the money-market rates are absent on that date;
    docs/lender_profile.md states R%/R1% are external and nullable. Returns None
    only when there is no profile or no anchor to resolve against. Reference-only.
    """
    if profile is None or anchor is None:
        return None
    try:
        rule = profile.rule_on(ensure_date(anchor))
    except ValueError:
        return None
    breakage = rule.breakage
    if breakage is None or not breakage.formula:
        return BreakageReference(
            formula=(breakage.formula if breakage is not None else None),
            computable=False,
            note="not computable: the lender profile carries no breakage formula",
        )
    quote = ensure_date(quote_date) if quote_date is not None else None
    mm = profile.money_market_on(quote) if quote is not None else None
    if mm is None or mm.funding_rate is None or mm.deposit_rate is None:
        return BreakageReference(
            formula=breakage.formula,
            computable=False,
            note="not computable: external R%/R1% money-market rates absent on the quote date",
        )
    return BreakageReference(
        formula=breakage.formula,
        computable=True,
        funding_rate=mm.funding_rate,
        deposit_rate=mm.deposit_rate,
        note="",
    )
