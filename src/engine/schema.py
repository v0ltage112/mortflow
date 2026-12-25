# src/engine/schema.py
"""Input schema loaders for the mortgage engine.

Finance-readable summary
------------------------
This module turns the analyst-edited YAML config and the bank statement CSV into
clean, typed values the engine can trust. It reads the property's identity and
module switches, the loan and its rate agreements, the output switches and any
payment-holiday windows, validates the parts that must not be guessed (a gap or
overlap between rate contracts, a reversed holiday window, a duplicated YAML
block), and resolves the lender profile. Nothing here does mortgage maths; if a
field were mis-read the final figures would silently inherit the error, so this
layer is deliberately strict and explicit.

Technical summary
-----------------
The public facade of the input layer. Re-exports the dataclasses from
``models``, the kind taxonomy from ``kinds`` and the profile-derived resolvers
from ``resolvers`` so every existing ``from src.engine.schema import ...``
caller keeps working. Owns the loaders (``load_inputs``,
``load_inputs_with_raw``, ``read_inputs_raw``, ``load_actuals``), the
duplicate-key YAML loader, and the block parsers and validators behind them.
"""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, List, Optional, Tuple

import yaml

from .helpers import ensure_date, ym_int, growth_to_decimal, month_index

if TYPE_CHECKING:  # pragma: no cover - typing only; pandas/numpy load lazily at runtime
    import pandas as pd
from .kinds import (
    DEFAULT_KIND,
    KIND_DEFAULT_TOGGLES,
    VALUATION_ONLY_KINDS,
    _KIND_ALIASES,
)
from .models import (
    Contract,
    ContractualStep,
    FollowOn,
    Inputs,
    Loan,
    OutputConfig,
    PaymentEvent,
    PaymentHoliday,
    PropertyMeta,
    RateBlock,
    StandingOverpayment,
    ValuationBlock,
)
from .profile import LenderProfile, resolve_lender_profile
from .resolvers import (
    BreakageReference,
    overpayment_cap_for_contract,
    resolve_breakage_reference,
    resolve_overpayment_cap_allowance,
)
from .schema_keys import scan_input_keys

__all__ = [
    # kind taxonomy (re-exported from kinds)
    "KIND_DEFAULT_TOGGLES", "DEFAULT_KIND", "VALUATION_ONLY_KINDS",
    # input dataclasses (re-exported from models)
    "RateBlock", "ContractualStep", "FollowOn", "StandingOverpayment", "PaymentEvent",
    "Contract", "Loan", "ValuationBlock", "PropertyMeta", "OutputConfig",
    "PaymentHoliday", "Inputs",
    # loaders
    "read_inputs_raw", "load_inputs_with_raw", "load_inputs", "load_actuals",
    # profile-derived resolvers (re-exported from resolvers)
    "BreakageReference", "resolve_overpayment_cap_allowance",
    "overpayment_cap_for_contract", "resolve_breakage_reference",
]


# Recognised payment-holiday modes. Parsed and validated but not
# yet applied to the schedule (parse-and-defer), so a typo is caught early while
# behaviour stays locked.
_VALID_PAYMENT_HOLIDAY_MODES = {"interest_only", "full_deferral"}

# The string spellings accepted for a boolean config value. Defined once so the
# meta toggles, the output flags, and the holiday capitalise flag all read a
# quoted boolean the same way (REVIEW-013).
_TRUTHY_STRINGS = {"1", "true", "yes", "on"}
_FALSY_STRINGS = {"0", "false", "no", "off", ""}


def _as_bool(value, default: bool = False, strict: bool = False) -> bool:
    """Coerce a YAML value to a bool, reading quoted strings correctly.

    Finance note: YAML ``false`` parses to a real bool, but a quoted ``"false"``
    parses to the non-empty string ``"false"``, which ``bool()`` would read as
    True. This normalises the common truthy/falsy spellings so a quoted flag
    never silently flips a module on or off.

    Technical note: with ``strict=True`` an unrecognised string raises instead of
    defaulting to False, so a typo such as ``write_excel: "maybe"`` is caught
    rather than silently disabling an artefact (REVIEW-013).
    """
    if value is None:
        return default
    if isinstance(value, str):
        s = value.strip().lower()
        if s in _TRUTHY_STRINGS:
            return True
        if s in _FALSY_STRINGS:
            return False
        if strict:
            raise ValueError(
                f"expected a boolean, got {value!r}; use one of "
                f"{sorted(_TRUTHY_STRINGS)} or {sorted(_FALSY_STRINGS)}"
            )
        return False
    return bool(value)


def _resolve_kind(raw_kind: Optional[str]) -> str:
    """Normalise a user-entered kind to one of the canonical kinds.

    Finance note: lets the config say 'residence' or 'BTL' and still land on the
    right module defaults. An unknown kind is a hard error so a typo never
    silently runs the wrong modules.
    """
    if raw_kind is None:
        return DEFAULT_KIND
    key = str(raw_kind).strip().lower()
    if key not in _KIND_ALIASES:
        # Fail loud: a misspelled kind must not silently fall back to a default
        # that would run the wrong set of modules.
        raise ValueError(
            f"Unknown property kind {raw_kind!r}. "
            f"Use one of: {sorted(set(_KIND_ALIASES.values()))}."
        )
    return _KIND_ALIASES[key]


def _repayment_day_to_int(value) -> int:
    """Normalise a new-schema ``repayment_day`` to the integer clamp_day expects.

    Finance note: the new Loan schema records the projected payment day either as
    a day-of-month integer or as the word ``month_end``. The engine's month
    scaffolding clamps a day-of-month into each month, so a month-end instruction
    becomes 31 (clamp_day then pins it to the real last day). A missing value
    falls back to the 1st, matching the legacy ``repayment_day_default`` default.

    REVIEW-005: a value that is present but not a day of month or ``month_end``
    raises rather than silently becoming the 1st, which would move every
    projected payment date without warning.
    """
    if value is None:
        return 1
    s = str(value).strip().lower()
    if s in {"month_end", "eom", "end_of_month", "month-end"}:
        return 31
    try:
        day = int(float(s))
    except (TypeError, ValueError):
        raise ValueError(
            f"repayment_day {value!r} is not a day of month or 'month_end'; "
            "use an integer 1-31 or the word month_end"
        )
    if not 1 <= day <= 31:
        raise ValueError(
            f"repayment_day {value!r} is out of range; use an integer 1-31 "
            "or the word month_end"
        )
    return day


def _resolve_meta(raw: dict) -> PropertyMeta:
    """Build :class:`PropertyMeta` from the optional ``meta`` block.

    Finance note: reads the property's identity and works out which modules run.
    The kind sets the defaults; an explicit 'mortgage / tax / valuation' line in
    meta overrides only that one module. A file with no meta behaves exactly as
    before: an investment property with mortgage, tax, and valuation all on.
    """
    meta_raw = (raw.get("meta") or {})
    # 'kind' is the going-forward key; 'mode' is the legacy spelling still read.
    kind = _resolve_kind(meta_raw.get("kind", meta_raw.get("mode")))
    defaults = KIND_DEFAULT_TOGGLES[kind]

    def _toggle(name: str) -> bool:
        # Explicit override wins, in either the bare ('tax') or suffixed
        # ('tax_enabled') spelling; otherwise inherit the kind default. A quoted
        # string flag ('false') is read as a bool, not as a truthy non-empty str.
        if meta_raw.get(name) is not None:
            return _as_bool(meta_raw[name], defaults[name])
        alt = f"{name}_enabled"
        if meta_raw.get(alt) is not None:
            return _as_bool(meta_raw[alt], defaults[name])
        return defaults[name]

    return PropertyMeta(
        property_id=str(meta_raw.get("property_id", "")),
        name=str(meta_raw.get("name", "")),
        kind=kind,
        mortgage_enabled=_toggle("mortgage"),
        tax_enabled=_toggle("tax"),
        valuation_enabled=_toggle("valuation"),
    )


def _resolve_output(raw: dict) -> OutputConfig:
    """Build :class:`OutputConfig` from the optional ``output`` block.

    Finance note: reads the output switches an analyst can set (write the
    workbook, write the CSVs, include the daily-events detail, pick a currency
    and locale, and choose the CSV sub-folder name). Every default reproduces the
    original behaviour for the switches, so a file with no ``output`` block, or
    one that omits a key, writes exactly what the engine wrote before these knobs
    were honoured (the CSVs sit under the default ``csv/`` sub-folder).
    """
    out_raw = (raw.get("output") or {})

    def _flag(name: str, default: bool) -> bool:
        # A missing key inherits the behaviour-preserving default; an explicit
        # value is coerced so 'true'/1/yes/on all read as True. REVIEW-013: an
        # unrecognised string raises rather than silently reading as False.
        return _as_bool(out_raw.get(name), default, strict=True)

    # Currency is recorded upper-cased and locale as-is; empty or missing values
    # fall back to the euro/Irish defaults that match today's behaviour.
    currency = str(out_raw.get("currency") or "EUR").strip().upper()
    locale = str(out_raw.get("locale") or "en_IE").strip()

    # The CSV sub-folder name. A missing key defaults to \"csv\"; an
    # explicit empty string (or null) restores the flat layout with the CSVs
    # beside the workbook. Trimming any surrounding slashes keeps it a single
    # safe folder name regardless of how it is typed.
    raw_csv_subdir = out_raw.get("csv_subdir", "csv")
    csv_subdir = ("" if raw_csv_subdir is None else str(raw_csv_subdir)).strip().strip("/\\\\")

    return OutputConfig(
        write_excel=_flag("write_excel", True),
        write_csv=_flag("write_csv", True),
        include_daily_events=_flag("include_daily_events", True),
        currency=currency,
        locale=locale,
        csv_subdir=csv_subdir,
    )


def _resolve_payment_holidays(bank_cfg: dict) -> List[PaymentHoliday]:
    """Parse and validate ``bank.payment_holidays`` without applying it.

    Finance note: reads each declared payment-holiday window and checks it is
    well formed (a real date range and a recognised mode) so a typo is caught
    early. The loader stops here on purpose: the windows are not yet fed into the
    schedule, because doing so would move Property A's locked early-month figures.
    Activation is a separate, validated change with a golden re-baseline.
    """
    holidays: List[PaymentHoliday] = []
    for ph in (bank_cfg.get("payment_holidays") or []):
        # A window must carry both ends; a half-open window is a config error.
        start = ensure_date(ph["start"])
        end = ensure_date(ph["end"])
        if end < start:
            raise ValueError(
                f"payment holiday end {end} is before start {start}; "
                "fix the window in the bank block"
            )
        mode = str(ph.get("mode", "interest_only")).strip().lower()
        if mode not in _VALID_PAYMENT_HOLIDAY_MODES:
            raise ValueError(
                f"unknown payment-holiday mode {mode!r}; "
                f"use one of {sorted(_VALID_PAYMENT_HOLIDAY_MODES)}"
            )
        # 'capitalise' defaults to True: unpaid interest is normally rolled up.
        # Read as a bool so a quoted 'false' does not flip to True.
        capitalise = _as_bool(ph.get("capitalise", True), True)
        holidays.append(PaymentHoliday(start=start, end=end, mode=mode, capitalise=capitalise))
    return holidays


class _StrictLoader(yaml.SafeLoader):
    """A SafeLoader that refuses duplicate mapping keys.

    Finance note: stock YAML silently keeps the last of two blocks with the same
    name, so a file with two 'tax:' sections would quietly drop one set of
    rules. This loader turns that into a loud error, so a duplicated block is
    fixed deliberately rather than masked.
    """


def _no_duplicate_keys(loader: _StrictLoader, node, deep: bool = False) -> dict:
    """Construct a mapping, raising on any repeated key.

    The actual mapping is built by the normal SafeLoader machinery (so nested
    structures and types behave exactly as before); this only pre-checks the
    keys at each mapping level for duplicates.
    """
    seen: set = set()
    for key_node, _value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in seen:
            raise yaml.constructor.ConstructorError(
                None, None,
                f"duplicate key {key!r} in YAML mapping; keep one canonical block",
                key_node.start_mark,
            )
        seen.add(key)
    return loader.construct_mapping(node, deep=deep)


_StrictLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _no_duplicate_keys
)


def _load_yaml_strict(path: Path) -> dict:
    """Read a YAML file strictly: duplicate keys and unknown keys both fail fast.

    Legacy/retired keys stay loadable but print a deprecation warning naming the
    replacement, so a half-migrated file is never silently wrong. The key scan
    shares its registry with tools/doctor (schema_keys), so the preflight
    checker and the loader agree on what is valid.
    """
    raw = yaml.load(Path(path).read_text(encoding="utf-8"), Loader=_StrictLoader)
    unknown, legacy, _inert = scan_input_keys(raw)
    if unknown:
        details = "; ".join(f"{key}: {reason}" for key, reason in unknown)
        raise ValueError(
            f"{path}: {details}. Fix the key name or remove it; see docs/inputs.md "
            "and run python -m tools.doctor"
        )
    for key, reason in legacy:
        print(
            f"[engine.schema] warning: {Path(path).name}: {key} is deprecated: {reason}",
            file=sys.stderr,
        )
    return raw


def _resolve_contractual_ladder(raw: dict, drawdown_date: Optional[date]) -> List[ContractualStep]:
    """Parse the optional ``contractual_ladder`` block into sorted steps.

    Finance note: reads the agreed instalment ladder an analyst enters from the
    bank's confirmation letters. Each entry carries the agreed monthly instalment
    plus when it takes effect, given either as a 1-based model ``month`` or as an
    ISO ``date`` (for example the date printed on the bank letter). Dates are
    normalised to the model month so the ladder lines up with the rest of the
    engine, which counts months from drawdown. A file with no ladder returns an
    empty list, which preserves today's behaviour: the engine falls back to
    known_first_payment and the recalculated PMT.

    Technical note: additive and side-effect free. The ladder may sit at the top
    level (alongside rate_blocks) or inside the loan block; the top level wins to
    mirror how rate_blocks are read. Within an entry an explicit ``month`` wins
    over a ``date``. A ``date`` needs a known drawdown date to normalise; a date
    supplied without one is a hard error rather than a silent guess.
    """
    # Top level first (mirrors rate_blocks), then the loan block as a fallback.
    entries = raw.get("contractual_ladder")
    if entries is None:
        entries = (raw.get("loan") or {}).get("contractual_ladder")
    if not entries:
        # No ladder declared: empty list keeps known_first_payment / PMT behaviour.
        return []

    steps: List[ContractualStep] = []
    for e in entries:
        # Resolve the effective month: an explicit month index wins; otherwise a
        # date is converted to the 1-based model month counted from drawdown.
        if e.get("month") is not None:
            start_month = int(e["month"])
        elif e.get("date") is not None:
            if drawdown_date is None:
                raise ValueError(
                    "a contractual_ladder entry uses a date but the loan has no "
                    "drawdown_date to normalise it against; use a month index or "
                    "add the loan block"
                )
            # month_index(drawdown, date) returns the 1-based model month.
            start_month = month_index(drawdown_date, ensure_date(e["date"]))
        else:
            raise ValueError("each contractual_ladder entry needs a 'month' or a 'date'")
        amount = float(e["amount"])  # agreed instalment in euro; required per entry
        # 'agreed' marks a bank-confirmed step; 'projection' is reserved for a
        # future fallback row. Default to agreed since the ladder holds confirmed terms.
        source = str(e.get("source", "agreed")).strip().lower()
        steps.append(ContractualStep(start_month=start_month, amount=amount, source=source))
    # Sort by effective month so every consumer reads the ladder in time order.
    steps.sort(key=lambda s: s.start_month)
    return steps


def _resolve_follow_on(raw: Optional[dict]) -> Optional[FollowOn]:
    """Parse a contract ``follow_on`` block; None when absent."""
    if not raw:
        return None
    return FollowOn(
        rate=(None if raw.get("rate") is None else float(raw["rate"])),
        rate_type=str(raw.get("rate_type", "variable")),
        basis=str(raw.get("basis", "") or ""),
        indicative=bool(raw.get("indicative", True)),
        note=str(raw.get("note", "") or ""),
    )


def _resolve_standing_overpayment(raw: Optional[dict]) -> Optional[StandingOverpayment]:
    """Parse a contract ``standing_overpayment`` block; None when absent."""
    if not raw:
        return None
    return StandingOverpayment(
        amount=float(raw["amount"]),
        start_date=ensure_date(raw["start_date"]),
        end_date=(ensure_date(raw["end_date"]) if raw.get("end_date") else None),
        note=str(raw.get("note", "") or ""),
    )


def _resolve_payment_events(entries) -> List[PaymentEvent]:
    """Parse a contract ``payment_events`` list; empty when absent."""
    out: List[PaymentEvent] = []
    for e in (entries or []):
        out.append(
            PaymentEvent(
                type=str(e.get("type", "")),
                start_date=ensure_date(e["start_date"]),
                end_date=(ensure_date(e["end_date"]) if e.get("end_date") else None),
                treatment=str(e.get("treatment", "") or ""),
                amount=(None if e.get("amount") is None else float(e["amount"])),
                note=str(e.get("note", "") or ""),
            )
        )
    return out


def _payment_holiday_from_event(event: PaymentEvent) -> Optional[PaymentHoliday]:
    """Map a contract ``payment_event`` of type ``payment_holiday`` to a legacy PaymentHoliday.

    Finance note: the payment break lives on the contract as a ``payment_event``
    (docs/contract_data_model.md Section A4) rather than in the legacy
    ``bank.payment_holidays`` block. The engine still exposes the
    parsed-and-deferred break through ``Inputs.payment_holidays`` so the
    validation, and any future activation, read one list regardless of which
    schema a file uses. The event's ``treatment`` carries the legacy ``mode``
    when it names a recognised one ('interest_only' | 'full_deferral'); any
    other treatment falls back to 'interest_only'. Unpaid interest on a break
    capitalises, so ``capitalise`` is True, matching the pre-migration default.

    Returns None for a non-holiday event or one missing an end date, so an
    unrelated or half-open event is skipped rather than guessed. A reversed
    window (end before start) is a config error and raises, mirroring the legacy
    bank-block validation.
    """
    # Only payment-holiday events map to the legacy holiday view; other event
    # types (for example a part_capital_increase) are not holidays.
    if event.type != "payment_holiday":
        return None
    # A holiday needs a closed window; a half-open event cannot be validated or
    # applied, so skip it rather than invent an end date.
    if event.end_date is None:
        return None
    # A reversed window is a config error, exactly as the legacy bank block treats it.
    if event.end_date < event.start_date:
        raise ValueError(
            f"payment holiday end {event.end_date} is before start "
            f"{event.start_date}; fix the window on the contract payment_event"
        )
    # The new-schema treatment carries the legacy mode when it names one;
    # anything else (or a blank) degrades to the interest-only default.
    treatment = (event.treatment or "").strip().lower()
    mode = treatment if treatment in _VALID_PAYMENT_HOLIDAY_MODES else "interest_only"
    # Unpaid interest on a break capitalises; the legacy default was True.
    return PaymentHoliday(
        start=event.start_date,
        end=event.end_date,
        mode=mode,
        capitalise=True,
    )


def _payment_holidays_from_contracts(contracts: List[Contract]) -> List[PaymentHoliday]:
    """Derive legacy PaymentHoliday records from every contract's payment_events.

    Finance note: gathers each ``payment_holiday`` payment_event across the
    loan's contracts and expresses it in the legacy PaymentHoliday shape, so a
    migrated file (holiday on the contract) and an un-migrated file (holiday in
    ``bank.payment_holidays``) both surface the same parsed-and-deferred break.
    A file with no contracts, or contracts with no holiday events, yields an
    empty list, so legacy samples are untouched.
    """
    out: List[PaymentHoliday] = []
    for contract in contracts:
        for event in contract.payment_events:
            holiday = _payment_holiday_from_event(event)
            if holiday is not None:
                out.append(holiday)
    return out


def _resolve_contracts(loan: dict) -> List[Contract]:
    """Parse the new-schema ``loan.contracts`` array (Section A).

    Finance note: reads the date-based contract objects that replace the
    month-number rate model. Returns an empty list when a file carries no
    ``contracts:`` key, which is every un-migrated legacy file, so nothing
    changes for those samples. Contracts are sorted by start_date.
    """
    out: List[Contract] = []
    for c in (loan.get("contracts") or []):
        out.append(
            Contract(
                id=str(c["id"]),
                start_date=ensure_date(c["start_date"]),
                end_date=(ensure_date(c["end_date"]) if c.get("end_date") else None),
                rate=float(c.get("rate", 0.0)),
                rate_type=str(c.get("rate_type", "fixed")),
                instalment=(None if c.get("instalment") is None else float(c["instalment"])),
                follow_on=_resolve_follow_on(c.get("follow_on")),
                standing_overpayment=_resolve_standing_overpayment(c.get("standing_overpayment")),
                payment_events=_resolve_payment_events(c.get("payment_events")),
                overpayment_cap_override=c.get("overpayment_cap_override"),
                breakage_override=c.get("breakage_override"),
            )
        )
    out.sort(key=lambda k: k.start_date)
    _validate_contract_contiguity(out)
    return out


def _validate_contract_contiguity(contracts: List[Contract]) -> None:
    """Reject a contracts array with a gap or an overlap between contracts.

    Finance note: the rate path is built from each contract's date span, and a
    month not covered by any contract silently borrows the final contract's
    rate (REVIEW-001). A gap or an overlap is therefore a config error, not a
    modelling choice, so it is caught here rather than mis-priced later. Each
    contract must start on the day after the previous one ends; only the final
    contract may be open-ended (no end_date).

    Technical note: a single contract, or an empty list, is always valid. The
    check is skipped for a contract with no end_date that is not the last one,
    because an open-ended contract in the middle would swallow every later
    contract; that is reported as its own error.
    """
    for i, contract in enumerate(contracts):
        is_last = i == len(contracts) - 1
        if contract.end_date is None:
            # Only the final contract may be open-ended; an earlier open-ended
            # contract would make every later contract unreachable.
            if not is_last:
                raise ValueError(
                    f"contract {contract.id!r} has no end_date but is not the last "
                    f"contract; only the final contract may be open-ended"
                )
            continue
        if is_last:
            # The final contract may be closed; nothing follows it to check.
            continue
        nxt = contracts[i + 1]
        expected = contract.end_date + timedelta(days=1)
        if nxt.start_date != expected:
            raise ValueError(
                f"contracts are not contiguous: {contract.id!r} ends "
                f"{contract.end_date} but {nxt.id!r} starts {nxt.start_date}; "
                f"expected {nxt.id!r} to start {expected} (the day after the "
                f"previous contract ends). Fix the dates so the rate path has "
                f"no gap or overlap."
            )


def _resolve_loan_v2(loan: dict, contracts: List[Contract], meta: PropertyMeta) -> Optional[Loan]:
    """Build the new-schema :class:`Loan` when a ``contracts:`` array is present.

    Finance note: parse of the loan-level facts (one drawdown of new money).
    Returns None for legacy files (no ``contracts:`` key), so the un-migrated
    samples and the Property A golden are untouched. property_id falls back to the
    meta block, which is where the sample files carry it.
    """
    if "contracts" in loan and not loan.get("contracts"):
        # REVIEW-003: an empty contracts array is a config error, not a legacy
        # file. Distinguish it from a file with no 'contracts' key at all (a
        # genuine legacy file), which still falls back to rate_blocks.
        raise ValueError(
            "the 'contracts' array is present but empty; either remove the key "
            "to use the legacy rate_blocks model, or list at least one contract"
        )
    if not loan.get("contracts"):
        return None
    return Loan(
        property_id=str(loan.get("property_id", getattr(meta, "property_id", "")) or ""),
        lender=str(loan.get("lender", "") or ""),
        drawdown_amount=float(loan.get("drawdown_amount", 0.0)),
        drawdown_date=ensure_date(loan["drawdown_date"]),
        total_term_months=int(loan.get("total_term_months", 0)),
        property_value=float(loan.get("property_value", 0.0)),
        contracts=contracts,
        maturity_date=(ensure_date(loan["maturity_date"]) if loan.get("maturity_date") else None),
        repayment_day=loan.get("repayment_day"),
        property_growth_pa=float(loan.get("property_growth_pa", 0.0)),
    )


def read_inputs_raw(path: Path) -> dict:
    """Read the inputs YAML exactly as the loader does, without parsing it.

    Finance note: the CLI, the valuation-only path and the portfolio rollup all
    need a few raw settings (portal snapshots, tax switches, the valuation
    block) alongside the parsed Inputs. Reading them here with the same strict,
    duplicate-key-checking loader means one file is read once per run and the
    raw view can never disagree with the parsed one.
    """
    return _load_yaml_strict(path)


def load_inputs_with_raw(path: Path, lenders_dir: Optional[Path] = None) -> Tuple[Inputs, dict]:
    """Parse inputs.yaml and return both the Inputs and the raw mapping.

    Finance note: the parsed result is identical to ``load_inputs``; the raw
    mapping comes along for free so a caller that also needs the portal
    snapshots or the tax switches does not have to open and parse the file a
    second time.

    Technical note: one strict parse feeds both halves, so the raw mapping is
    exactly what the Inputs were built from.
    """
    raw = _load_yaml_strict(path)
    return _build_inputs(raw, path, lenders_dir), raw


def load_inputs(path: Path, lenders_dir: Optional[Path] = None) -> Inputs:
    """Parse the YAML modelling configuration into an :class:`Inputs` object.

    Finance note: this reads the analyst-edited config file and produces the one
    validated picture the model runs on. Defaults and unit-normalisation (for
    example treating a growth of 3 as 3%) happen here, so this is where the
    assumptions behind every final number are locked in.

    ``lenders_dir`` says where the ``lenders`` folder lives. Left as None it is
    the folder beside the property folders (two levels up from the inputs file,
    the data-tree convention). A caller that loads a copy of the inputs from
    somewhere else (the baseline tool writes its effective config into the
    output folder for audit) passes the original location so the lender profile
    is still found instead of silently going missing.
    """
    # Strict parse: a repeated top-level block (for example two 'tax:' sections)
    # is now an error rather than a silent last-wins.
    raw = _load_yaml_strict(path)
    return _build_inputs(raw, path, lenders_dir)


def _build_inputs(raw: dict, path: Path, lenders_dir: Optional[Path] = None) -> Inputs:
    """Build :class:`Inputs` from an already-parsed inputs mapping.

    Finance note: every validation and normalisation the loader performs happens
    here - the property kind and its module toggles, the loan facts, the rate
    path, the output switches, the payment-holiday windows, and the lender
    profile - so this is where the assumptions behind every final number are
    locked in.
    """
    # Identity + module toggles. Resolved first so a no-mortgage property can
    # legitimately skip the loan block below.
    meta = _resolve_meta(raw)

    # The loan block is optional when the mortgage module is off. An
    # owned-outright property may omit it entirely; loan-derived fields then
    # fall back to neutral defaults so Inputs still constructs (the valuation-
    # only path does not read them). A mortgage-on property with a loan
    # block present is unchanged.
    loan = (raw.get("loan") or {})
    if meta.mortgage_enabled and not loan:
        raise ValueError(
            "mortgage module is enabled but the 'loan' block is missing; "
            "add a loan block or set the property kind/toggle to mortgage off"
        )

    blocks = [RateBlock(**rb) for rb in (raw.get("rate_blocks") or [])]
    strat = raw.get("strategy_at_refix", "RecalculatePayment")
    overp = raw.get("overpay_rules", [])
    lumps = raw.get("lump_sums", [])
    mod = raw.get("modelling", {})
    end_date = mod.get("end_date", None)

    # Read bank.merge_standing_extra_into_payment
    bank_cfg = (raw.get("bank") or {})
    merge_mode_raw = str(bank_cfg.get("merge_standing_extra_into_payment", "auto")).strip().lower()
    if merge_mode_raw in {"1", "true", "yes"}:
        merge_mode = "true"
    elif merge_mode_raw in {"0", "false", "no"}:
        merge_mode = "false"
    else:
        merge_mode = "auto"

    # Output artefact switches + currency/locale. Defaults reproduce the
    # original behaviour, so an unchanged config writes unchanged files.
    output_cfg = _resolve_output(raw)

    # Payment-holiday windows are parsed and validated but not yet
    # applied to the schedule (parse-and-defer). Reading them here keeps the one
    # validation point with the rest of the loader; activation moves the golden
    # master and is a separate, validated change.
    payment_holidays = _resolve_payment_holidays(bank_cfg)

    # Optional property valuation blocks (re/valuations + growth regime changes)
    vblocks_raw = (loan.get("valuation_blocks") or [])
    vblocks: List[ValuationBlock] = []
    for vb in vblocks_raw:
        vblocks.append(
            ValuationBlock(
                start=ensure_date(vb["start"]),
                base_value=float(vb["value"]),
                # Growth normalisation now lives in helpers.growth_to_decimal
                # (one definition shared by schema, valuation, and the CLI).
                growth_pa=growth_to_decimal(vb.get("growth_pa", loan.get("property_growth_pa", 0.0))),
            )
        )
    vblocks = sorted(vblocks, key=lambda b: b.start)

    # Reconcile config (absolute EUR tolerance)
    rec_cfg = (raw.get("reconcile") or {})
    try:
        ok_abs = float(rec_cfg.get("ok_abs_eur", 0.01))
    except Exception:
        ok_abs = 0.01

    # Bank posting order
    post_ord = str(bank_cfg.get("posting_order", "debit_then_post")).strip().lower()
    if post_ord not in {"post_then_debit", "debit_then_post"}:
        post_ord = "debit_then_post"

    # Loan-derived dates are read only when present; a no-mortgage file leaves
    # them as None and the valuation-only path does not consult them.
    drawdown = ensure_date(loan["drawdown_date"]) if loan.get("drawdown_date") else None
    first_pay = ensure_date(loan["first_payment_date"]) if loan.get("first_payment_date") else None

    # Resolve the agreed contractual ladder (dates normalised to
    # model months using the drawdown date) and the dedicated payment-level
    # Difference tolerance. Both are additive: an absent block leaves the ladder
    # empty and the tolerance at its default, so this session changes no figure.
    contractual_ladder = _resolve_contractual_ladder(raw, drawdown)
    attribution_cfg = (raw.get("attribution") or {})
    try:
        payment_unattributed_ok_abs = float(attribution_cfg.get("payment_unattributed_ok_abs_eur", 0.01))
    except Exception:
        # A malformed value degrades to the safe default rather than crashing the run.
        payment_unattributed_ok_abs = 0.01

    # Parse of the new date-based contract schema and the lender
    # profile. A legacy file (no `contracts:` key, no `lender`) leaves contracts
    # empty, loan_v2 None, and profile None.
    lender = (loan.get("lender") if loan else None)
    contracts = _resolve_contracts(loan)
    loan_v2 = _resolve_loan_v2(loan, contracts, meta)

    # The payment break moved from the legacy bank.payment_holidays
    # block onto the contract as a payment_event (docs/contract_data_model.md
    # Section A4). Derive the legacy PaymentHoliday view from the contracts and
    # union it with any bank block, de-duped on the (start, end) window, so
    # Inputs.payment_holidays surfaces the parsed-and-deferred break for both the
    # migrated and the un-migrated schema without double-counting a file that
    # still carries both. Reference/validation-only: no output figure consumes
    # payment_holidays, so the golden master stays byte-identical.
    _seen_holiday_windows = {(h.start, h.end) for h in payment_holidays}
    for _ph in _payment_holidays_from_contracts(contracts):
        if (_ph.start, _ph.end) not in _seen_holiday_windows:
            payment_holidays.append(_ph)
            _seen_holiday_windows.add((_ph.start, _ph.end))

    profile: Optional[LenderProfile] = None
    if lender:
        # The lender profile lives in a ``lenders`` folder beside the property
        # folders, two levels up from a property's inputs file. An explicit
        # ``lenders_dir`` wins so a caller loading an audited copy of the
        # inputs from the output folder still resolves the real profile.
        profile_dir = (
            Path(lenders_dir)
            if lenders_dir is not None
            else Path(path).resolve().parent.parent / "lenders"
        )
        try:
            profile = resolve_lender_profile(str(lender), profile_dir)
        except FileNotFoundError:
            # REVIEW-004: a lender key with no discoverable profile is not fatal
            # (the parse must not break a run), but it silently disables the
            # overpayment cap, the breakage reference, and the Modified
            # Following payment-date convention. The cap is an emitted figure,
            # so warn loudly rather than degrade in silence.
            print(
                f"[engine.schema] warning: lender profile {lender!r} not found "
                f"under {profile_dir}; the overpayment cap, breakage reference, "
                f"and payment-date convention will be unavailable for this run",
                file=sys.stderr,
            )
            profile = None

    # When the new-schema contracts array is present (loan_v2
    # resolved), the loan-level scalar facts are sourced from the new keys and
    # the known first payment is the first contract's agreed instalment. Legacy
    # files (no contracts) keep sourcing the old keys unchanged, so those runs
    # and the still-legacy Property B/C samples stay byte-identical.
    if loan_v2 is not None:
        property_price_val = float(loan.get("property_value", loan.get("property_price", 0.0)))
        principal_val = float(loan.get("drawdown_amount", loan.get("principal_at_drawdown", 0.0)))
        first_contract_instalment = (
            contracts[0].instalment if (contracts and contracts[0].instalment is not None) else None
        )
        known_first_val = (
            float(first_contract_instalment)
            if first_contract_instalment is not None
            else float(loan.get("known_first_payment", 0.0))
        )
        repayment_day_val = _repayment_day_to_int(
            loan.get("repayment_day", loan.get("repayment_day_default", 1))
        )
    else:
        property_price_val = float(loan.get("property_price", 0.0))
        principal_val = float(loan.get("principal_at_drawdown", 0.0))
        known_first_val = float(loan.get("known_first_payment", 0.0))
        repayment_day_val = int(loan.get("repayment_day_default", 1))

    return Inputs(
        property_price=property_price_val,
        principal_at_drawdown=principal_val,
        drawdown_date=drawdown,
        total_term_months=int(loan.get("total_term_months", 0)),
        first_payment_date=first_pay,
        known_first_payment=known_first_val,
        repayment_day_default=repayment_day_val,
        property_growth_pa=float(loan.get("property_growth_pa", 0.0)),
        rate_blocks=blocks,
        strategy_at_refix=str(strat),
        overpay_rules=overp,
        lump_sums=lumps,
        modelling_end_date=(ensure_date(end_date) if end_date else None),
        day_count=str(mod.get("day_count", "ACT/365")),
        merge_extra_mode=merge_mode,
        valuation_blocks=vblocks,
        reconcile_ok_abs_eur=ok_abs,
        posting_order=post_ord,
        meta=meta,
        output=output_cfg,
        payment_holidays=payment_holidays,
        contractual_ladder=contractual_ladder,
        payment_unattributed_ok_abs_eur=payment_unattributed_ok_abs,
        lender=lender,
        contracts=contracts,
        loan_v2=loan_v2,
        profile=profile,
    )


def load_actuals(csv_path: Path) -> pd.DataFrame:
    """Load bank statement events from the CSV exported by the lender.

    Finance note: this is the real bank activity (drawdown, payments, interest
    postings) the model reconciles against. Getting the sign convention and the
    month grouping right here is what lets the Reconcile sheet compare model and
    bank like for like.

    The helper keeps the transformation logic in one place so that tests and
    CLI invocations agree on how to interpret the CSV.  Amount sign conventions
    match the bank feed: payments are negative while interest and drawdown
    amounts are positive.
    """
    # Imported lazily so the loader stays importable without pandas/numpy for
    # the light tools (doctor, help) that never read a bank CSV.
    import numpy as np
    import pandas as pd

    df = pd.read_csv(csv_path, parse_dates=["date"])
    df["date"] = df["date"].dt.date
    df["ym"] = df["date"].apply(ym_int)
    df["type"] = df["type"].astype(str).str.strip().str.title()
    if "run_balance" not in df.columns:
        df["run_balance"] = np.nan
    return df
