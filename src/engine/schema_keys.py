# src/engine/schema_keys.py
"""The input-key registry shared by the loader (strict) and the doctor (friendly).

Finance-readable summary
------------------------
One place knows which keys an inputs.yaml file may carry. The loader uses this
registry to fail fast on an unknown block or key, so a typo can never be
silently ignored; it warns (without failing) on retired legacy keys so a
half-migrated file stays loadable. ``tools.doctor`` uses the same scan to
report every finding per property. Keeping the registry here means the loader
and the preflight checker can never disagree about what is valid.
"""
from __future__ import annotations

from typing import Dict, List, Tuple

# Top-level blocks, including the legacy schema blocks (reported as legacy so
# they are not mistaken for typos).
KNOWN_ROOT_KEYS = {
    "meta", "loan", "valuation", "strategy_at_refix", "lump_sums", "bank",
    "reconcile", "output", "modelling", "tax", "attribution",
    "rate_blocks", "overpay_rules", "contractual_ladder",
}

# Keys understood inside each block (legacy spellings included, so the
# legacy-key scan, not the unknown-key scan, reports them).
KNOWN_KEYS: Dict[str, set] = {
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

# Retired legacy keys: still accepted (warning, not error) so a half-migrated
# file keeps loading, with a pointer to the replacement.
LEGACY_KEYS: Dict[Tuple[str, str], str] = {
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

# Keys that load (or are ignored) but that no output consumes yet.
INERT_KEYS: Dict[Tuple[str, str], str] = {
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
INERT_CONTRACT_KEYS = {
    "follow_on": "parsed but not yet applied",
    "overpayment_cap_override": "parsed but not yet applied",
    "breakage_override": "parsed but not yet applied",
}

Finding = Tuple[str, str]


def scan_input_keys(raw) -> Tuple[List[Finding], List[Finding], List[Finding]]:
    """Return (unknown, legacy, inert) findings for a parsed inputs mapping.

    Each finding is ``(dotted_key, reason)``. ``raw`` need not be well formed:
    a non-mapping input yields no findings rather than raising. The loader
    treats ``unknown`` as an error and ``legacy`` as a warning; ``doctor``
    reports all three.
    """
    unknown: List[Finding] = []
    legacy: List[Finding] = []
    inert: List[Finding] = []
    if not isinstance(raw, dict):
        return unknown, legacy, inert

    def classify(dotted: str, scope: str, key: str, allowed_name: str) -> None:
        pair = (scope, key)
        if pair in LEGACY_KEYS:
            legacy.append((dotted, LEGACY_KEYS[pair]))
        elif pair in INERT_KEYS:
            inert.append((dotted, INERT_KEYS[pair]))
        elif key not in KNOWN_KEYS[allowed_name]:
            unknown.append((dotted, "unknown key"))

    # Top-level blocks.
    for key in raw.keys():
        key_s = str(key)
        pair = ("", key_s)
        if pair in LEGACY_KEYS:
            legacy.append((key_s, LEGACY_KEYS[pair]))
        elif key_s not in KNOWN_ROOT_KEYS:
            unknown.append((key_s, "unknown top-level block"))

    # Simple blocks.
    for block in ("meta", "loan", "valuation", "bank", "reconcile", "output",
                  "modelling", "tax", "attribution"):
        mapping = raw.get(block)
        if isinstance(mapping, dict):
            for key in mapping.keys():
                classify(f"{block}.{key}", block, str(key), block)

    # Contracts and their nested objects.
    loan = raw.get("loan") if isinstance(raw.get("loan"), dict) else {}
    for i, contract in enumerate(loan.get("contracts") or []):
        if not isinstance(contract, dict):
            continue
        label = f"loan.contracts[{i}]"
        for key in contract.keys():
            key_s = str(key)
            pair = ("contract", key_s)
            if pair in LEGACY_KEYS:
                legacy.append((f"{label}.{key_s}", LEGACY_KEYS[pair]))
            elif pair in INERT_KEYS:
                inert.append((f"{label}.{key_s}", INERT_KEYS[pair]))
            elif key_s in INERT_CONTRACT_KEYS:
                inert.append((f"{label}.{key_s}", INERT_CONTRACT_KEYS[key_s]))
            elif key_s not in KNOWN_KEYS["contract"]:
                unknown.append((f"{label}.{key_s}", "unknown key"))
        for sub_name, sub_allowed in (
            ("standing_overpayment", "standing_overpayment"),
            ("payment_events", "payment_event"),
        ):
            sub = contract.get(sub_name)
            is_list = isinstance(sub, list)
            entries = sub if is_list else ([sub] if isinstance(sub, dict) else [])
            for j, entry in enumerate(entries):
                if not isinstance(entry, dict):
                    continue
                suffix = f"[{j}]" if is_list else ""
                sub_label = f"{label}.{sub_name}{suffix}"
                for key in entry.keys():
                    key_s = str(key)
                    pair = (sub_allowed, key_s)
                    if pair in LEGACY_KEYS:
                        legacy.append((f"{sub_label}.{key_s}", LEGACY_KEYS[pair]))
                    elif pair in INERT_KEYS:
                        inert.append((f"{sub_label}.{key_s}", INERT_KEYS[pair]))
                    elif key_s not in KNOWN_KEYS[sub_allowed]:
                        unknown.append((f"{sub_label}.{key_s}", "unknown key"))

    # Revaluation blocks, bank holidays and reconcile snapshots.
    for i, vblock in enumerate(loan.get("valuation_blocks") or []):
        if isinstance(vblock, dict):
            for key in vblock.keys():
                if str(key) not in KNOWN_KEYS["valuation_blocks"]:
                    unknown.append((f"loan.valuation_blocks[{i}].{key}", "unknown key"))

    valuation = raw.get("valuation") if isinstance(raw.get("valuation"), dict) else {}
    for i, vblock in enumerate(valuation.get("blocks") or []):
        if isinstance(vblock, dict):
            for key in vblock.keys():
                if str(key) not in KNOWN_KEYS["valuation_blocks"]:
                    unknown.append((f"valuation.blocks[{i}].{key}", "unknown key"))

    bank = raw.get("bank") if isinstance(raw.get("bank"), dict) else {}
    for i, holiday in enumerate(bank.get("payment_holidays") or []):
        if isinstance(holiday, dict):
            for key in holiday.keys():
                if str(key) not in KNOWN_KEYS["payment_holidays"]:
                    unknown.append((f"bank.payment_holidays[{i}].{key}", "unknown key"))

    reconcile = raw.get("reconcile") if isinstance(raw.get("reconcile"), dict) else {}
    for i, snap in enumerate(reconcile.get("snapshots") or []):
        if isinstance(snap, dict):
            for key in snap.keys():
                if str(key) not in KNOWN_KEYS["snapshots"]:
                    unknown.append((f"reconcile.snapshots[{i}].{key}", "unknown key"))

    return unknown, legacy, inert

