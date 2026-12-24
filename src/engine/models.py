# src/engine/models.py
"""Input data structures for the mortgage engine.

Finance-readable summary
------------------------
The shapes the engine's inputs take: the rate path, the agreed instalment
ladder, the date-based contracts (a loan's sequence of rate agreements),
revaluation blocks, the property's identity and module switches, the output
switches, bank payment-holiday windows, and the canonical ``Inputs`` object
every reported number is derived from. Nothing here reads a file or does any
maths.

Technical summary
-----------------
Plain dataclasses only: ``RateBlock``, ``ContractualStep``, ``FollowOn``,
``StandingOverpayment``, ``PaymentEvent``, ``Contract``, ``Loan``,
``ValuationBlock``, ``PropertyMeta``, ``OutputConfig``, ``PaymentHoliday`` and
the frozen ``Inputs`` (with ``.copy()`` / ``.clone()`` for scenario clones).
Depends only on ``profile`` (for the resolved lender profile's type), so it sits
at the bottom of the dependency graph.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date
from typing import List, Optional

from .profile import LenderProfile

__all__ = [
    "RateBlock", "ContractualStep", "FollowOn", "StandingOverpayment", "PaymentEvent",
    "Contract", "Loan", "ValuationBlock", "PropertyMeta", "OutputConfig",
    "PaymentHoliday", "Inputs",
]


@dataclass
class RateBlock:
    """Continuous rate assumption for a span of model months.

    Finance note: each block says \"from month X to month Y the annual rate is
    Z\". Together the blocks are the loan's interest-rate path, which drives both
    accrued interest and any payment recalculation at a refix.
    """

    start_month: int       # 1-based from drawdown
    end_month: int
    annual_rate: float     # decimal p.a., e.g. 0.0365
    kind: str              # 'fixed' or 'variable' (informational)


@dataclass
class ContractualStep:
    """One agreed contractual instalment, effective from a model month.

    Finance note: the contractual ladder generalises the single
    ``known_first_payment`` into a list of agreed instalments, one per
    contractual step (drawdown, then each refix the bank has confirmed). Each
    step says \"from this model month the agreed monthly instalment is this euro
    amount\". Steps the bank has not confirmed yet are simply left out of the
    ladder, and the engine keeps falling back to the recalculated model PMT,
    which is clearly a projection rather than an agreed figure. This is the
    agreed-terms source of truth that the Phase 7 payment attribution reconciles
    the observed bank debit against; on its own it changes no modelled number.
    """

    start_month: int        # 1-based model month from drawdown this step applies from
    amount: float           # agreed contractual instalment in euro
    source: str = "agreed"  # 'agreed' (bank-confirmed) | 'projection' (model PMT fallback)


# --- Phase 10 / S1: date-based contract model (additive) ---
# Section A of docs/contract_data_model.md replaces the month-number rate model
# with a date-based contracts array: loan-level facts (one drawdown of new money)
# separated from contract-level facts (a sequence of rate agreements). As of
# Phase 10 / S2 the rate path and the recurring overpayment are consumed from
# these shapes; the legacy fields remain as the fallback for un-migrated files.

@dataclass
class FollowOn:
    """A directional roll-to rate for after a contract's fixed period (A2).

    Finance note: non-binding. Projections past a contract's end_date use it
    only as a clearly flagged provisional assumption; adding a refix contract
    supersedes it.
    """

    rate: Optional[float] = None
    rate_type: str = "variable"
    basis: str = ""
    indicative: bool = True
    note: str = ""


@dataclass
class StandingOverpayment:
    """A recurring voluntary overpayment window attached to a contract (A3)."""

    amount: float
    start_date: date
    end_date: Optional[date] = None
    note: str = ""


@dataclass
class PaymentEvent:
    """A date-based, contract-scoped payment event (A4).

    Finance note: covers a payment break (interest-only plus capitalise) and a
    formalised part-capital instalment increase (contractual, not an
    overpayment).
    """

    type: str                       # payment_holiday | part_capital_increase | ...
    start_date: date
    end_date: Optional[date] = None
    treatment: str = ""             # interest_only | capitalise | instalment_increase
    amount: Optional[float] = None
    note: str = ""


@dataclass
class Contract:
    """One rate agreement over a loan's life (Section A Contract object).

    Finance note: a fixed period plus a directional follow-on. A refix advances
    no new money, so it is a new Contract on the same loan. instalment is the
    contractual monthly repayment; None means the engine derives it via PMT.
    """

    id: str
    start_date: date
    end_date: Optional[date] = None
    rate: float = 0.0
    rate_type: str = "fixed"
    instalment: Optional[float] = None
    follow_on: Optional[FollowOn] = None
    standing_overpayment: Optional[StandingOverpayment] = None
    payment_events: List[PaymentEvent] = field(default_factory=list)
    overpayment_cap_override: Optional[dict] = None
    breakage_override: Optional[dict] = None


@dataclass
class Loan:
    """Loan-level facts for the new schema: one drawdown of new money (Section A).

    Finance note: money advanced is a loan fact; the rate agreements over time
    are the contracts. A property has exactly one loan and one or more
    contracts.
    """

    property_id: str
    lender: str
    drawdown_amount: float
    drawdown_date: date
    total_term_months: int
    property_value: float
    contracts: List[Contract] = field(default_factory=list)
    maturity_date: Optional[date] = None
    repayment_day: Optional[str] = None   # int-as-value or 'month_end'; projected dates only
    property_growth_pa: float = 0.0


@dataclass
class ValuationBlock:
    """A user-specified revaluation of the property.

    Finance note: a valuation block pins a new property value and growth rate
    from a given date (for example a surveyor revaluation at a refix). It feeds
    the property value and therefore the loan-to-value figures.
    """

    start: date          # effective date of new base valuation
    base_value: float    # the revalued amount from which growth applies
    growth_pa: float     # decimal p.a. (0.01 => 1%)


@dataclass
class PropertyMeta:
    """Identity and module switches for one property.

    Finance note: this answers \"which property is this, and which parts of the
    model run for it\". The kind sets sensible defaults (a let property runs the
    rental-tax module, your own home does not); the three toggles let you flip a
    single module without changing the kind.
    """

    property_id: str          # stable folder-style id, e.g. 'property-a'
    name: str                 # human label, e.g. 'Property A'
    kind: str                 # canonical: investment | primary | owned_outright
    mortgage_enabled: bool    # run the loan schedule and reconcile
    tax_enabled: bool         # run the Form 11 rental-tax module
    valuation_enabled: bool   # track property value (and LTV when a loan exists)


@dataclass
class OutputConfig:
    """Which output artefacts to write and how to format money.

    Finance note: these switches decide what the run leaves on disk and how
    currency is shown. They do not change a single modelled figure; they only
    gate which files appear, which currency symbol the workbook uses, and which
    sub-folder the CSVs land in. The defaults match what the engine wrote before
    these knobs were honoured, so an unchanged config produces an unchanged set
    of files (bar the Phase 8 csv/ sub-folder, which is the new default layout).
    """

    write_excel: bool = True            # write the .xlsx workbook
    write_csv: bool = True              # write the .csv artefacts
    include_daily_events: bool = True   # include the daily events sheet + events_daily.csv
    currency: str = "EUR"               # ISO code; selects the workbook money symbol
    locale: str = "en_IE"               # locale tag; recorded (see note below)
    # Phase 8 / S3: sub-folder under each property's output directory that every
    # CSV is written into; the headline .xlsx stays at the property root. Default
    # \"csv\" gives <slug>_model.xlsx + csv/. An empty string (or null) restores the
    # flat layout with the CSVs beside the workbook.
    csv_subdir: str = "csv"


@dataclass
class PaymentHoliday:
    """A bank payment-holiday window (parsed and validated, not yet applied).

    Finance note: a payment holiday is a period where the borrower pays reduced
    or no instalments and unpaid interest may be capitalised. Activating one
    changes the early-month figures and therefore the locked golden master, so
    Phase 6 deliberately only reads and validates the block. Turning it into
    real schedule behaviour is a separate, validated, re-baselined change.
    """

    start: date          # first day of the holiday window
    end: date            # last day of the holiday window (inclusive)
    mode: str            # 'interest_only' | 'full_deferral'
    capitalise: bool     # whether unpaid interest is added to the balance


@dataclass(frozen=True)
class Inputs:
    """Canonical representation of the YAML modelling configuration.

    Finance note: this is the single, validated picture of the property the
    engine runs on (price, principal, term, payment day, rate path, overpayment
    rules, and which modules apply). Every reported number is derived from these
    fields.
    """

    property_price: float
    principal_at_drawdown: float
    drawdown_date: date
    total_term_months: int
    first_payment_date: date
    known_first_payment: float
    repayment_day_default: int
    property_growth_pa: float           # decimal (0.01 -> 1% p.a.). If >1, treated as %
    rate_blocks: List[RateBlock]
    strategy_at_refix: str              # 'RecalculatePayment' | 'TermReduction'
    overpay_rules: List[dict]           # standing extras (by start month)
    lump_sums: List[dict]               # exact-date one-offs: {date, amount}
    modelling_end_date: Optional[date]
    day_count: str = "ACT/365"
    # Phase 2: how to treat recurring extras when there *is* a bank payment line that month.
    # \"true\"  -> assume extra included in the bank Payment (suppress separate Extra)
    # \"false\" -> always post a separate Extra
    # \"auto\"  -> behave like \"true\" (default)
    merge_extra_mode: str = "auto"
    # Optional; overrides simple growth if provided.
    valuation_blocks: List[ValuationBlock] = field(default_factory=list)
    reconcile_ok_abs_eur: float = 0.01
    posting_order: str = "debit_then_post"  # 'debit_then_post' | 'post_then_debit'
    # Phase 6 / S2: identity + module toggles. Optional default keeps the
    # dataclass field order valid; load_inputs always populates it.
    meta: Optional[PropertyMeta] = None
    # Phase 6 / S4: output artefact switches + currency/locale. Optional default
    # keeps the dataclass field order valid; load_inputs always populates it.
    output: OutputConfig = field(default_factory=OutputConfig)
    # Phase 6 / S4: parsed-and-validated payment-holiday windows. Not applied to
    # the schedule yet (parse-and-defer); kept so a future phase can activate it.
    payment_holidays: List[PaymentHoliday] = field(default_factory=list)
    # Phase 7 / S1: the agreed contractual ladder and the dedicated tolerance for
    # the payment-level Difference column. Both are optional with behaviour-
    # preserving defaults: an empty ladder means the engine keeps using
    # known_first_payment and the RecalculatePayment fallback exactly as before,
    # and the tolerance is unused until S3 emits the column.
    contractual_ladder: List[ContractualStep] = field(default_factory=list)
    payment_unattributed_ok_abs_eur: float = 0.01

    # --- NEW in Phase 10 / S1: append after the last existing field ---
    # The new date-based contract schema and the resolved lender profile,
    # parsed additively. Defaults keep legacy files (no `contracts:` key)
    # byte-identical: no contracts, no loan_v2, no profile.
    lender: Optional[str] = None
    contracts: List[Contract] = field(default_factory=list)
    loan_v2: Optional[Loan] = None
    profile: Optional[LenderProfile] = None

    def copy(self, **changes) -> "Inputs":
        """Return a new Inputs with the given fields replaced (frozen-safe clone).

        Finance note: Inputs is immutable (a frozen dataclass), so scenario work
        never mutates the baseline in place. ``inputs.copy(merge_extra_mode=...)``
        returns an independent Inputs with just those fields changed; the
        original is untouched. ``.clone()`` is an alias. Design decision #5 and
        the foundation for the Phase 14 clone-and-perturb scenarios.
        """
        return replace(self, **changes)

    # Alias so either name reads naturally at the call site.
    clone = copy
