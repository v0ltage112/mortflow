# tools/doctor.py
"""Preflight check for a mortflow data folder: what is missing or ignored.

Finance-readable summary
------------------------
Before a run, this is the one command that answers "what inputs does mortflow
need, where does it look for them, and is anything missing or being silently
ignored?". It reads the configured data folder, checks every enabled property
in ``portfolio.yaml``, loads its ``inputs.yaml``, resolves the lender profile
and the tenancy file, and inspects ``actuals.csv``. It prints the effective
settings for each property and lists any problems, warnings, and keys that are
present but not consumed. Nothing is written to disk.

Exit codes: 0 = every checked property is usable (warnings may still print),
1 = at least one problem must be fixed, 2 = no portfolio file to check.

Usage
-----
    python -m tools.doctor
    python -m tools.doctor --portfolio D:/data/portfolio.yaml
"""
from __future__ import annotations

import argparse
import csv
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

# Make the repo root importable when run as `python tools/doctor.py`.
_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import yaml  # noqa: E402

from src.engine.kinds import _KIND_ALIASES, VALUATION_ONLY_KINDS  # noqa: E402
from src.engine.schema import load_inputs_with_raw  # noqa: E402
from src.paths import (  # noqa: E402
    resolve_data_dir_with_source,
    resolve_out_dir_with_source,
    resolve_relative,
)
from src.tax import load_tenancies  # noqa: E402


# --------------------------- schema knowledge ---------------------------------

# What a portfolio.yaml may declare.
_PORTFOLIO_ROOT_KEYS = {"portfolio_name", "properties", "output"}
_PORTFOLIO_ENTRY_KEYS = {
    "name", "property_kind", "inputs", "actuals", "enabled", "out_dir",
    "tax_enabled", "sequence",
}

# Top-level blocks of inputs.yaml, including the legacy schema blocks so they
# are flagged by name rather than reported as unknown.
_KNOWN_ROOT_KEYS = {
    "meta", "loan", "valuation", "strategy_at_refix", "lump_sums", "bank",
    "reconcile", "output", "modelling", "tax", "attribution",
    "rate_blocks", "overpay_rules", "contractual_ladder",
}

_MORTGAGE_KINDS = {"investment", "primary"}

# Keys the loader understands inside each block (legacy spellings included, so
# the retired-key check, not the unknown-key check, reports them).
_KNOWN_KEYS: Dict[str, set] = {
    "meta": {
        "property_id", "name", "kind", "mode", "mortgage", "tax", "valuation",
        "mortgage_enabled", "tax_enabled", "valuation_enabled",
    },
    "loan": {
        "property_id", "lender", "drawdown_amount", "drawdown_date",
        "total_term_months", "property_value", "property_growth_pa",
        "repayment_day", "first_payment_date", "maturity_date", "contracts",
        "valuation_blocks", "property_price", "principal_at_drawdown",
        "known_first_payment", "repayment_day_default", "contractual_ladder",
        "overpayment_cap_pct",
    },
    "contract": {
        "id", "start_date", "end_date", "rate", "rate_type", "instalment",
        "standing_overpayment", "payment_events", "follow_on",
        "overpayment_cap_override", "breakage_override",
    },
    "standing_overpayment": {"amount", "start_date", "end_date", "note"},
    "payment_event": {"type", "start_date", "end_date", "treatment", "amount", "note"},
    "valuation_blocks": {"start", "value", "growth_pa"},
    "valuation": {
        "base_date", "base_value", "value", "start", "growth_pa", "as_of_date",
        "cost_basis_value", "cost_basis_note", "blocks", "valuation_blocks",
    },
    "bank": {
        "day_count", "rounding_decimals", "merge_standing_extra_into_payment",
        "interest_posting_rule", "posting_order", "payment_holidays",
    },
    "payment_holidays": {"start", "end", "mode", "capitalise"},
    "reconcile": {"ok_abs_eur", "snapshots"},
    "snapshots": {"date", "balance"},
    "output": {
        "write_excel", "write_csv", "include_daily_events", "currency",
        "locale", "csv_subdir",
    },
    "modelling": {"end_date", "day_count"},
    "tax": {
        "enabled", "jurisdiction", "tenancy_file", "use_posting_date_for_year",
        "deductible_percentage_by_year", "deductible_windows", "audit",
    },
    "attribution": {"payment_unattributed_ok_abs_eur"},
}

# Keys that still load but belong to the retired legacy schema. Using one is a
# warning, not an error, so a half-migrated file stays explainable.
_LEGACY_KEYS: Dict[Tuple[str, str], str] = {
    ("", "rate_blocks"): "legacy month-number rate model; use loan.contracts",
    ("", "overpay_rules"): "legacy overlay; use contracts[].standing_overpayment",
    ("", "contractual_ladder"): "legacy; use contracts[].instalment",
    ("meta", "mode"): "legacy spelling of meta.kind",
    ("loan", "property_price"): "legacy spelling of loan.property_value",
    ("loan", "principal_at_drawdown"): "legacy spelling of loan.drawdown_amount",
    ("loan", "known_first_payment"): "legacy; use contracts[0].instalment",
    ("loan", "repayment_day_default"): "legacy spelling of loan.repayment_day",
    ("loan", "contractual_ladder"): "legacy; use contracts[].instalment",
    ("loan", "overpayment_cap_pct"): "retired scalar; the cap comes from the lender profile",
}

# Keys the loader parses (or ignores) but no output consumes yet. Reported as
# notes so a reader does not wonder why a setting changed nothing.
_INERT_KEYS: Dict[Tuple[str, str], str] = {
    ("bank", "day_count"): "not read; the engine uses modelling.day_count",
    ("bank", "rounding_decimals"): "not read",
    ("bank", "interest_posting_rule"): "not read",
    ("bank", "payment_holidays"): "parsed but not yet applied to the schedule",
    ("output", "locale"): "recorded but not used for formatting",
    ("tax", "jurisdiction"): "not read",
    ("tax", "use_posting_date_for_year"): "not read (interest always uses the posting date)",
    ("tax", "deductible_windows"): "not read",
}

# Contract-level keys parsed but not yet applied by the engine.
_INERT_CONTRACT_KEYS = {
    "follow_on": "parsed but not yet applied",
    "overpayment_cap_override": "parsed but not yet applied",
    "breakage_override": "parsed but not yet applied",
}


# ------------------------------ result shape ----------------------------------

@dataclass
class PropertyResult:
    """The diagnosis for one portfolio entry."""

    name: str
    kind: str
    enabled: bool
    lines: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)


# ------------------------------ helper checks ---------------------------------

def _norm_kind(value) -> str:
    """Normalise a user-entered kind spelling to a canonical kind ('' if absent)."""
    if value is None:
        return ""
    key = str(value).strip().lower()
    if not key:
        return ""
    return _KIND_ALIASES.get(key, key)


def _unknown_keys(found: Dict, allowed: set) -> List[str]:
    """Return keys in ``found`` that are not in ``allowed``, in file order."""
    if not isinstance(found, dict):
        return []
    return [str(k) for k in found.keys() if k not in allowed]


def _check_inputs_keys(raw: dict, result: PropertyResult) -> None:
    """Flag legacy, inert and unknown keys across the inputs mapping."""
    for key in raw.keys():
        key_s = str(key)
        pair = ("", key_s)
        if pair in _LEGACY_KEYS:
            result.warnings.append(f"{key_s}: {_LEGACY_KEYS[pair]}")
        elif key_s not in _KNOWN_ROOT_KEYS:
            result.warnings.append(f"{key_s}: unknown top-level block (ignored by the loader)")

    def _scan(mapping, scope: str, allowed_name: str, label: str) -> None:
        if not isinstance(mapping, dict):
            return
        for key in mapping.keys():
            key_s = str(key)
            pair = (scope, key_s)
            if pair in _LEGACY_KEYS:
                result.warnings.append(f"{label}.{key_s}: {_LEGACY_KEYS[pair]}")
            elif pair in _INERT_KEYS:
                result.notes.append(f"{label}.{key_s}: {_INERT_KEYS[pair]}")
            elif key_s not in _KNOWN_KEYS[allowed_name]:
                result.warnings.append(
                    f"{label}.{key_s}: unknown key (ignored by the loader)"
                )

    for block in ("meta", "loan", "valuation", "bank", "reconcile", "output",
                  "modelling", "tax", "attribution"):
        _scan(raw.get(block), block, block, block)

    loan = raw.get("loan") if isinstance(raw.get("loan"), dict) else {}
    for i, contract in enumerate(loan.get("contracts") or []):
        if not isinstance(contract, dict):
            continue
        label = f"loan.contracts[{i}]"
        _scan(contract, "contract", "contract", label)
        for key, reason in _INERT_CONTRACT_KEYS.items():
            if key in contract:
                result.notes.append(f"{label}.{key}: {reason}")
        _scan(contract.get("standing_overpayment"), "standing_overpayment",
              "standing_overpayment", f"{label}.standing_overpayment")
        for j, event in enumerate(contract.get("payment_events") or []):
            _scan(event, "payment_event", "payment_event", f"{label}.payment_events[{j}]")
    for i, vblock in enumerate(loan.get("valuation_blocks") or []):
        _scan(vblock, "valuation_blocks", "valuation_blocks",
              f"loan.valuation_blocks[{i}]")

    valuation = raw.get("valuation") if isinstance(raw.get("valuation"), dict) else {}
    for i, vblock in enumerate(valuation.get("blocks") or []):
        _scan(vblock, "valuation_blocks", "valuation_blocks", f"valuation.blocks[{i}]")

    bank = raw.get("bank") if isinstance(raw.get("bank"), dict) else {}
    for i, holiday in enumerate(bank.get("payment_holidays") or []):
        _scan(holiday, "payment_holidays", "payment_holidays",
              f"bank.payment_holidays[{i}]")

    reconcile = raw.get("reconcile") if isinstance(raw.get("reconcile"), dict) else {}
    for i, snap in enumerate(reconcile.get("snapshots") or []):
        _scan(snap, "snapshots", "snapshots", f"reconcile.snapshots[{i}]")


def _check_actuals(actuals_path: Path, result: PropertyResult) -> None:
    """Validate the bank feed's columns and summarise its range."""
    if not actuals_path.exists():
        result.errors.append(f"actuals file not found: {actuals_path}")
        return
    try:
        with actuals_path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            columns = [c.strip() for c in (reader.fieldnames or [])]
            missing = [c for c in ("date", "type", "amount") if c not in columns]
            if missing:
                result.errors.append(
                    f"actuals.csv is missing column(s) {missing}; expected date, type, amount"
                )
                return
            dates: List[str] = []
            kinds = set()
            rows = 0
            for row in reader:
                rows += 1
                if row.get("date"):
                    dates.append(row["date"].strip())
                if row.get("type"):
                    kinds.add(row["type"].strip().title())
    except OSError as exc:
        result.errors.append(f"could not read actuals file {actuals_path}: {exc}")
        return
    if rows == 0:
        result.errors.append(f"actuals file has no data rows: {actuals_path}")
        return
    start, end = (min(dates), max(dates)) if dates else ("?", "?")
    result.lines.append(
        f"actuals: {rows} rows, {start}..{end}, types: {', '.join(sorted(kinds)) or 'none'}"
    )
    if "run_balance" not in columns:
        result.notes.append("actuals.csv has no run_balance column (optional)")


def _check_tenancy(
    inputs_path: Path, raw: dict, tax_enabled: bool, result: PropertyResult
) -> None:
    """Report which tenancy file is used and flag unread or missing data."""
    if not tax_enabled:
        result.lines.append("tenancy: not needed (tax off)")
        return
    tax_cfg = raw.get("tax") or {}
    preferred = resolve_relative(inputs_path, tax_cfg.get("tenancy_file", "tenancy.local.yaml"))
    fallback = resolve_relative(inputs_path, "tenancy.sample.yaml")
    if preferred.exists():
        chosen = preferred
    elif fallback.exists():
        chosen = fallback
        result.warnings.append(
            f"tenancy file not found at {preferred.name}; falling back to {fallback.name}"
        )
    else:
        result.errors.append(
            f"tax is enabled but no tenancy file exists at {preferred} or {fallback}"
        )
        return
    try:
        tenancies, _policy, tenancy_raw = load_tenancies(preferred, fallback)
    except Exception as exc:  # malformed YAML or a missing required key
        result.errors.append(f"tenancy file {chosen} could not be read: {exc}")
        return
    result.lines.append(f"tenancy: {chosen.name} ({len(tenancies)} entries)")
    if not tenancies:
        result.warnings.append("tax is enabled but the tenancy file declares no tenancies")
    entries = tenancy_raw.get("tenancies") or []
    if isinstance(entries, list):
        for i, entry in enumerate(entries):
            if isinstance(entry, dict) and "payment_day_of_month" in entry:
                result.warnings.append(
                    f"tenancies[{i}].payment_day_of_month is not read by the loader; "
                    "use rent_due_day"
                )


def _check_valuation_only(raw: dict, result: PropertyResult) -> None:
    """Mirror the engine's valuation-only preconditions."""
    valuation = raw.get("valuation") or {}
    base_value = valuation.get("base_value", valuation.get("value"))
    base_date = valuation.get("base_date", valuation.get("start"))
    if base_value is None or float(base_value or 0.0) <= 0.0:
        result.errors.append(
            "valuation-only property needs valuation.base_value (or .value) > 0"
        )
    if base_date is None:
        result.errors.append(
            "valuation-only property needs valuation.base_date (or .start)"
        )
    modelling = raw.get("modelling") or {}
    if not modelling.get("end_date"):
        result.errors.append("valuation-only property needs modelling.end_date")


# ------------------------------ property check ---------------------------------

def check_property(portfolio_path: Path, entry: Dict) -> PropertyResult:
    """Diagnose one portfolio entry and return its result."""
    name = str(entry.get("name", "?"))
    kind = _norm_kind(entry.get("property_kind"))
    enabled = bool(entry.get("enabled", False))
    result = PropertyResult(name=name, kind=kind, enabled=enabled)

    for key in _unknown_keys(entry, _PORTFOLIO_ENTRY_KEYS):
        result.warnings.append(f"portfolio entry has unknown key '{key}' (ignored)")

    if not entry.get("inputs"):
        result.errors.append("portfolio entry is missing the 'inputs' path")
        return result

    has_actuals = bool(entry.get("actuals"))
    is_valuation_only = kind in VALUATION_ONLY_KINDS or (not kind and not has_actuals)
    if kind in _MORTGAGE_KINDS and not has_actuals:
        result.errors.append(
            f"portfolio entry kind '{kind}' has no 'actuals' path; only an "
            "owned-outright property may omit it"
        )
    if is_valuation_only and has_actuals:
        result.warnings.append(
            "owned-outright entry lists 'actuals'; the valuation-only path ignores it"
        )

    if not enabled:
        result.lines.append("disabled in portfolio.yaml; not checked")
        return result

    inputs_path = resolve_relative(portfolio_path, entry["inputs"])
    result.lines.append(f"inputs: {inputs_path}")
    if not inputs_path.exists():
        result.errors.append(f"inputs file not found: {inputs_path}")
        return result

    try:
        inputs, raw = load_inputs_with_raw(inputs_path)
    except Exception as exc:  # parse/validation error: report it, stop for this property
        result.errors.append(f"inputs file could not be loaded: {exc}")
        return result

    meta = inputs.meta
    if meta is not None:
        modules = (
            f"mortgage {'on' if meta.mortgage_enabled else 'off'}, "
            f"tax {'on' if meta.tax_enabled else 'off'}, "
            f"valuation {'on' if meta.valuation_enabled else 'off'}"
        )
        result.lines.append(f"kind: {meta.kind}; modules: {modules}")

    raw_tax_enabled = bool((raw.get("tax") or {}).get("enabled", False))
    if kind and meta is not None and kind != meta.kind:
        result.warnings.append(
            f"portfolio property_kind '{entry.get('property_kind')}' does not match "
            f"inputs meta.kind '{meta.kind}'"
        )
    portfolio_tax = bool(entry.get("tax_enabled", False))
    if meta is not None and "tax_enabled" in entry and portfolio_tax != meta.tax_enabled:
        result.warnings.append(
            f"portfolio tax_enabled={portfolio_tax} does not match "
            f"inputs meta.tax_enabled={meta.tax_enabled}"
        )
    if meta is not None and raw_tax_enabled != meta.tax_enabled:
        result.warnings.append(
            f"inputs tax.enabled={raw_tax_enabled} does not match the module toggle "
            f"(meta.tax_enabled={meta.tax_enabled})"
        )

    if meta is not None and meta.mortgage_enabled:
        result.lines.append(
            f"loan: drawdown {inputs.drawdown_date}, term {inputs.total_term_months} months, "
            f"value {inputs.property_price:g}, currency {inputs.output.currency}"
        )
        contract_ids = ", ".join(c.id for c in inputs.contracts)
        result.lines.append(
            f"contracts: {len(inputs.contracts)}"
            + (f" ({contract_ids})" if contract_ids else "")
        )
        if not inputs.contracts and not inputs.rate_blocks:
            result.errors.append(
                "mortgage is on but there are no contracts and no legacy rate_blocks"
            )
        if inputs.modelling_end_date is not None:
            result.lines.append(f"modelling horizon: {inputs.modelling_end_date}")
        if inputs.lender:
            if inputs.profile is None:
                search = inputs_path.resolve().parent.parent / "lenders"
                result.errors.append(
                    f"lender profile '{inputs.lender}' not found under {search}; expected "
                    f"{inputs.lender}.local.yaml, {inputs.lender}.yaml or sample_lender.yaml"
                )
            else:
                result.lines.append(
                    f"lender: {inputs.lender} -> {inputs.profile.lender_id} "
                    f"({inputs.profile.display_name})"
                )
        if has_actuals:
            _check_actuals(resolve_relative(portfolio_path, entry["actuals"]), result)
        else:
            result.errors.append("mortgage property has no 'actuals' path")

    if meta is not None and not meta.mortgage_enabled:
        _check_valuation_only(raw, result)
        if inputs.modelling_end_date is not None:
            result.lines.append(f"modelling horizon: {inputs.modelling_end_date}")

    tax_enabled = bool(meta.tax_enabled) if meta is not None else raw_tax_enabled
    _check_tenancy(inputs_path, raw, tax_enabled, result)
    _check_inputs_keys(raw, result)
    return result


# ------------------------------ entry point ------------------------------------

def _print_result(result: PropertyResult) -> None:
    """Print one property's diagnosis to stdout."""
    if not result.enabled:
        state = "disabled"
    elif result.errors:
        state = "PROBLEM"
    elif result.warnings:
        state = "warning"
    else:
        state = "ok"
    kind = f" ({result.kind})" if result.kind else ""
    print(f"\n{result.name}{kind} - {state}")
    for line in result.lines:
        print(f"  {line}")
    for item in result.errors:
        print(f"  ERROR:   {item}")
    for item in result.warnings:
        print(f"  warning: {item}")
    for item in result.notes:
        print(f"  note:    {item}")


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entry point: check the configured data folder and report."""
    parser = argparse.ArgumentParser(
        description="Check a mortflow data folder: missing inputs, retired keys, wiring."
    )
    parser.add_argument(
        "--portfolio",
        type=Path,
        default=None,
        help="Path to portfolio.yaml (default: portfolio.yaml in the configured data folder)",
    )
    args = parser.parse_args(argv)

    data_dir, data_source = resolve_data_dir_with_source()
    out_dir, out_source = resolve_out_dir_with_source()
    portfolio_path = (
        Path(args.portfolio) if args.portfolio is not None else data_dir / "portfolio.yaml"
    )

    print("[doctor] mortflow input check")
    print(f"  data folder: {data_dir}  (from: {data_source})")
    print(f"  out folder:  {out_dir}  (from: {out_source})")
    print(f"  portfolio:   {portfolio_path}")

    if not portfolio_path.is_file():
        print(
            f"\n[doctor] no portfolio file at {portfolio_path}; point at your data "
            "folder with: python -m tools.setup_local",
            file=sys.stderr,
        )
        return 2

    try:
        raw_portfolio = yaml.safe_load(portfolio_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        print(f"\n[doctor] portfolio.yaml could not be parsed: {exc}", file=sys.stderr)
        return 2
    if not isinstance(raw_portfolio, dict) or not isinstance(
        raw_portfolio.get("properties"), list
    ):
        print(f"\n[doctor] {portfolio_path} is missing a 'properties' list", file=sys.stderr)
        return 2

    for key in _unknown_keys(raw_portfolio, _PORTFOLIO_ROOT_KEYS):
        print(f"[doctor] warning: portfolio.yaml has unknown key '{key}' (ignored)")

    entries = [e for e in raw_portfolio["properties"] if isinstance(e, dict)]
    results = [check_property(portfolio_path, entry) for entry in entries]
    for result in results:
        _print_result(result)

    errors = sum(len(r.errors) for r in results)
    warnings = sum(len(r.warnings) for r in results)
    checked = sum(1 for r in results if r.enabled)
    print(
        f"\n[doctor] {checked} enabled propert{'y' if checked == 1 else 'ies'} checked, "
        f"{len(results) - checked} disabled: {errors} error(s), {warnings} warning(s)"
    )
    if errors:
        print(
            "[doctor] fix the ERROR item(s) above before running mortflow",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())




