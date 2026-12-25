# tools/workbook.py
"""Excel input workbook: create mortflow.xlsx and compile it to model inputs.

Finance-readable summary
------------------------
Non-technical users should never need to edit a text file. This tool writes a
single Excel workbook (mortflow.xlsx) whose yellow cells are the only places to
type, and turns a filled-in copy into the same portfolio.yaml / inputs.yaml /
actuals.csv / tenancy.local.yaml / lender files the engine already reads. The
maths and the locked test numbers are untouched: the workbook only compiles to
the existing inputs.

Usage
-----
    python -m mortflow workbook template   # writes mortflow.xlsx in the data folder
    python -m mortflow workbook import     # compiles mortflow.xlsx to model files
    python -m mortflow run                  # imports the workbook first when present

Sheets read by the compiler: Properties, Contracts, Valuation, Actuals, Tenancy,
Lender. "Start here" and "Example" are reference only.
"""
from __future__ import annotations

import argparse
import calendar
import csv
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

# Make the repo root importable when run as `python tools/workbook.py`.
_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import yaml  # noqa: E402
from openpyxl import Workbook, load_workbook  # noqa: E402
from openpyxl.comments import Comment  # noqa: E402
from openpyxl.styles import Alignment, Font, PatternFill  # noqa: E402
from openpyxl.worksheet.datavalidation import DataValidation  # noqa: E402

from src.engine.helpers import slugify  # noqa: E402
from src.engine.kinds import _KIND_ALIASES  # noqa: E402
from src.paths import resolve_data_dir  # noqa: E402

XLSX_FILENAME = "mortflow.xlsx"
_SAMPLE_LENDER = _REPO_ROOT / "data_sample" / "lenders" / "sample_lender.yaml"
_KINDS = ("investment", "primary", "owned_outright")

_PROPERTY_HEADERS = [
    "Name", "Kind", "Enabled", "Tax on", "Currency", "Folder", "Lender",
    "Drawdown amount", "Drawdown date", "Term months", "Property value",
    "Growth %", "Repayment day", "First payment date", "Rate %", "Rate type",
    "Instalment", "Model end date", "Reconcile tolerance",
]
_CONTRACT_HEADERS = [
    "Property", "Contract id", "Start date", "End date", "Rate %", "Rate type",
    "Instalment", "Overpayment amount", "Overpayment start", "Overpayment end",
]
_VALUATION_HEADERS = [
    "Property", "Base date", "Base value", "Growth %", "As-of date", "Cost basis",
]
_ACTUALS_HEADERS = ["Property", "Date", "Type", "Amount", "Run balance"]
_TENANCY_HEADERS = [
    "Property", "Tenancy id", "Start", "End", "Rent", "Frequency",
    "Pay in advance", "Rent due day", "Deposit", "RTB registered", "RTB number",
    "RTB date",
]
_LENDER_HEADERS = [
    "Lender key", "Effective from", "Cap percent %", "Cap floor",
    "Breakage formula", "Payment date convention", "Day count",
]


# --------------------------- reading helpers ----------------------------------

def _read_sheet(ws) -> List[Dict[str, Tuple[object, str]]]:
    """Return sheet rows as dicts of header -> (value, number_format)."""
    rows = list(ws.iter_rows())
    if not rows:
        return []
    headers: List[str] = []
    for cell in rows[0]:
        headers.append(str(cell.value).strip() if cell.value is not None else "")
    records: List[Dict[str, Tuple[object, str]]] = []
    for row in rows[1:]:
        values = {
            headers[i]: (row[i].value, row[i].number_format or "General")
            for i in range(min(len(headers), len(row)))
            if headers[i]
        }
        if all(v[0] is None or str(v[0]).strip() == "" for v in values.values()):
            continue  # blank row
        records.append(values)
    return records


def _val(rec: Dict, key: str):
    pair = rec.get(key)
    return pair[0] if pair else None


def _fmt(rec: Dict, key: str) -> str:
    pair = rec.get(key)
    return pair[1] if pair else "General"


def _text(rec: Dict, key: str, default: str = "") -> str:
    value = _val(rec, key)
    if value is None:
        return default
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value).strip()
    return text if text else default


def _bool(rec: Dict, key: str, default: bool) -> bool:
    value = _val(rec, key)
    if value is None or str(value).strip() == "":
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"true", "yes", "y", "1", "on"}:
        return True
    if text in {"false", "no", "n", "0", "off"}:
        return False
    raise ValueError(f"'{key}' should be true or false, got {value!r}")


def _num(rec: Dict, key: str) -> Optional[float]:
    value = _val(rec, key)
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "").replace("€", "").replace("£", "")
    if not text:
        return None
    return float(text)


def _percent(rec: Dict, key: str) -> Optional[float]:
    """Read a percentage cell as a decimal (3.65 -> 0.0365).

    A cell typed as 3.65 means 3.65%. A cell already formatted as a percentage
    in Excel (stored as 0.0365 with a percent format) is taken as-is.
    """
    value = _val(rec, key)
    if value is None or str(value).strip() == "":
        return None
    if isinstance(value, str):
        text = value.strip()
        if text.endswith("%"):
            return float(text[:-1].strip().replace(",", "")) / 100.0
        return float(text.replace(",", "")) / 100.0
    number = float(value)
    if "%" in _fmt(rec, key):
        return number
    return number / 100.0


def _date_iso(rec: Dict, key: str) -> Optional[str]:
    value = _val(rec, key)
    if value is None or str(value).strip() == "":
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    for pattern in ("%Y-%m-%d", "%d/%m/%Y", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(text, pattern).date().isoformat()
        except ValueError:
            continue
    raise ValueError(f"'{key}' is not a date I can read: {value!r} (use 2026-03-31 or 31/03/2026)")


def _add_months(start: date, months: int) -> date:
    """Return ``start`` shifted by ``months`` calendar months (day clamped)."""
    total = start.year * 12 + (start.month - 1) + months
    year, month_index = divmod(total, 12)
    month = month_index + 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


# --------------------------- template writing ---------------------------------

_HEADER_FILL = PatternFill("solid", fgColor="0F5A43")
_HEADER_FONT = Font(bold=True, color="FFFFFF", size=11)
_INPUT_FILL = PatternFill("solid", fgColor="FFF7D6")
_TITLE_FONT = Font(bold=True, size=16)
_BOLD = Font(bold=True)
_WRAP = Alignment(wrap_text=True, vertical="top")


def _input_sheet(
    wb: Workbook,
    title: str,
    headers: List[str],
    widths: List[int],
    validations: Optional[Dict[str, Sequence[str]]] = None,
    comments: Optional[Dict[str, str]] = None,
):
    """Create one yellow-input sheet with styled headers, widths and dropdowns."""
    ws = wb.create_sheet(title)
    ws.append(headers)
    for cell in ws[1]:
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    ws.row_dimensions[1].height = 30
    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[ws.cell(row=1, column=idx).column_letter].width = width
    ws.freeze_panes = "A2"
    for row in ws.iter_rows(min_row=2, max_row=250, min_col=1, max_col=len(headers)):
        for cell in row:
            cell.fill = _INPUT_FILL
    for header, options in (validations or {}).items():
        col = headers.index(header) + 1
        letter = ws.cell(row=1, column=col).column_letter
        dv = DataValidation(
            type="list", formula1='"' + ",".join(options) + '"', allow_blank=True
        )
        ws.add_data_validation(dv)
        dv.add(f"{letter}2:{letter}500")
    for header, text in (comments or {}).items():
        col = headers.index(header) + 1
        ws.cell(row=1, column=col).comment = Comment(text, "mortflow", width=280, height=120)
    return ws


def _write_start_here(ws) -> None:
    """Fill the opening instruction sheet in plain words."""
    ws.column_dimensions["A"].width = 120
    lines = [
        ("mortflow - one Excel file to fill in", _TITLE_FONT),
        ("", None),
        ("How to use this workbook", _BOLD),
        ("1. Type only in the yellow cells. Leave a cell blank when it does not apply.", None),
        ("2. Properties: one row per property. Kind is investment (rented out), primary (your home) or owned_outright (no mortgage).", None),
        ("3. Contracts: only needed when a property has more than one rate period (for example a fixed rate then a refix).", None),
        ("   If you add any rows for a property here, those rows are used instead of the single Rate on the Properties sheet.", None),
        ("4. Valuation: for owned_outright properties only (the value and growth assumption).", None),
        ("5. Actuals: copy your bank rows here - Date, Type (Payment / Interest / Drawdown), Amount (payments are negative).", None),
        ("6. Tenancy: only for rented properties with tax on.", None),
        ("7. Lender: optional. Leave the sheet empty to use the sample lender rulebook.", None),
        ("8. Save the file, then double-click run.bat (it checks your files and rebuilds everything).", None),
        ("   From a terminal you can run:   python -m mortflow check   and then   python -m mortflow run", None),
        ("", None),
        ("Rates and growth are typed as percentages: 3.65 means 3.65%. Dates can be typed as 2026-03-31 or 31/03/2026, or picked as dates.", None),
        ("The Example sheet shows a filled-in set of rows. It is for reference only and is not read.", None),
        ("Running mortflow rewrites portfolio.yaml and the per-property files from this workbook. Edit the workbook, not those files.", None),
    ]
    for row_index, (text, font) in enumerate(lines, start=1):
        cell = ws.cell(row=row_index, column=1, value=text)
        cell.alignment = _WRAP
        if font is not None:
            cell.font = font


def _write_example(wb: Workbook) -> None:
    """Add an unread Example sheet with one fictitious worked row per sheet."""
    ws = wb.create_sheet("Example")
    ws.column_dimensions["A"].width = 120
    ws.cell(
        row=1, column=1,
        value="Example rows (reference only - this sheet is not read by mortflow)",
    ).font = _TITLE_FONT
    row = 3
    blocks = [
        ("Properties", _PROPERTY_HEADERS, [[
            "Example Flat", "investment", "true", "true", "EUR", "example-flat",
            "sample_lender", 300000, "2024-01-15", 360, 350000, 3.0, 5, "2024-02-05",
            3.65, "fixed", 1370.00, "2054-01-15", 300,
        ]]),
        ("Contracts (optional)", _CONTRACT_HEADERS, [
            ["Example Flat", "C1", "2024-01-15", "2029-01-14", 3.65, "fixed", 1370.00,
             100.0, "2025-01-15", "2029-01-14"],
            ["Example Flat", "C2", "2029-01-15", "", 4.20, "variable", "", "", "", ""],
        ]),
        ("Valuation (owned outright only)", _VALUATION_HEADERS, [[
            "Example Home", "2020-01-01", 250000, 3.0, "2026-01-01", 260000,
        ]]),
        ("Actuals (bank rows)", _ACTUALS_HEADERS, [
            ["Example Flat", "2024-02-05", "Payment", -1370.00, 298630.00],
            ["Example Flat", "2024-02-29", "Interest", 1012.50, 299642.50],
        ]),
        ("Tenancy (tax on only)", _TENANCY_HEADERS, [[
            "Example Flat", "T1", "2024-02-01", "", 1500.00, "monthly", "true", 1,
            1500.00, "true", "123456", "2024-02-10",
        ]]),
        ("Lender (optional)", _LENDER_HEADERS, [[
            "sample_lender", "2020-01-01", 10, 65,
            "principal_x_rate_differential_x_remaining_years", "modified_following",
            "ACT/365",
        ]]),
    ]
    for title, headers, rows in blocks:
        ws.cell(row=row, column=1, value=title).font = _BOLD
        row += 1
        for col, header in enumerate(headers, start=1):
            cell = ws.cell(row=row, column=col, value=header)
            cell.font = _HEADER_FONT
            cell.fill = _HEADER_FILL
            cell.alignment = Alignment(wrap_text=True, vertical="center")
        row += 1
        for values in rows:
            for col, value in enumerate(values, start=1):
                ws.cell(row=row, column=col, value=value)
            row += 1
        row += 1


def write_template(path: Path) -> Path:
    """Write a fresh mortflow.xlsx template to ``path`` and return the path."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "Start here"
    _write_start_here(ws)
    _input_sheet(
        wb, "Properties", _PROPERTY_HEADERS,
        [22, 14, 10, 10, 10, 16, 16, 16, 14, 12, 16, 10, 14, 16, 10, 12, 12, 14, 14],
        validations={
            "Kind": list(_KINDS), "Enabled": ["true", "false"],
            "Tax on": ["true", "false"], "Rate type": ["fixed", "variable"],
        },
        comments={
            "Name": "A short name you will recognise, for example 'Flat 2'. Used for the folder and output file names.",
            "Kind": "investment = rented out, primary = your home, owned_outright = no mortgage.",
            "Enabled": "true to include this property in a run.",
            "Tax on": "true for a rented property where you file a tax return; false otherwise.",
            "Currency": "EUR, GBP, USD or PKR; each property keeps its own currency.",
            "Folder": "Optional folder name. Leave blank to derive it from the name.",
            "Lender": "Key of the lender rulebook (blank = sample_lender).",
            "Drawdown date": "The date the loan money arrived (the value date).",
            "Term months": "Total term in months, for example 360 for 30 years.",
            "Growth %": "Assumed yearly growth, typed as 3.65 for 3.65%.",
            "Repayment day": "Day of the month 1-31, or the word month_end.",
            "Rate %": "The yearly rate as a percentage: type 3.65, not 0.0365.",
            "Instalment": "The agreed monthly payment, as it appears on the bank statement.",
            "Model end date": "Optional. Leave blank to use drawdown plus term (or base date plus 30 years).",
            "Reconcile tolerance": "How close model and bank must be to count as matching (default 300).",
        },
    )
    _input_sheet(
        wb, "Contracts", _CONTRACT_HEADERS,
        [18, 12, 14, 14, 10, 12, 12, 16, 16, 16],
        validations={"Rate type": ["fixed", "variable"]},
        comments={
            "Property": "Must match a Name on the Properties sheet.",
            "Start date": "First day of this rate period.",
            "End date": "Last day of this rate period. Leave blank for the final open-ended period.",
            "Overpayment amount": "Optional standing monthly overpayment during this period.",
        },
    )
    _input_sheet(
        wb, "Valuation", _VALUATION_HEADERS, [18, 14, 16, 10, 14, 16],
        comments={
            "Property": "Must match a Name on the Properties sheet.",
            "Base value": "The property value on the base date, in its own currency.",
            "Growth %": "Assumed yearly growth, typed as 3.5 for 3.5%.",
        },
    )
    _input_sheet(
        wb, "Actuals", _ACTUALS_HEADERS, [18, 14, 12, 14, 16],
        validations={"Type": ["Payment", "Interest", "Drawdown"]},
        comments={
            "Property": "Must match a Name on the Properties sheet.",
            "Date": "Date of the bank transaction.",
            "Type": "Payment, Interest or Drawdown.",
            "Amount": "Payments are negative; interest and drawdown are positive.",
            "Run balance": "Optional: the bank balance after the transaction.",
        },
    )
    _input_sheet(
        wb, "Tenancy", _TENANCY_HEADERS,
        [18, 12, 14, 14, 12, 12, 14, 14, 12, 14, 16, 14],
        validations={
            "Frequency": ["monthly", "weekly", "fortnightly"],
            "Pay in advance": ["true", "false"],
            "RTB registered": ["true", "false"],
        },
    )
    _input_sheet(
        wb, "Lender", _LENDER_HEADERS, [16, 14, 14, 12, 36, 24, 12],
        validations={
            "Payment date convention": ["modified_following", "day_clamp"],
            "Day count": ["ACT/365"],
        },
        comments={
            "Lender key": "Leave the whole sheet empty to use the sample lender rulebook.",
            "Effective from": "The date this rule version starts to apply.",
            "Cap percent %": "Overpayment allowance as a percentage of the monthly payment: 10 for 10%.",
        },
    )
    _write_example(wb)
    wb.save(path)
    return path


# --------------------------- compiling to model files -------------------------

def _canonical_kind(value: str, where: str) -> str:
    key = (value or "").strip().lower()
    kind = _KIND_ALIASES.get(key)
    if kind not in _KINDS:
        raise ValueError(
            f"{where}: Kind must be investment, primary or owned_outright (got {value!r})"
        )
    return kind


def _required_text(rec: Dict, key: str, where: str) -> str:
    text = _text(rec, key)
    if not text:
        raise ValueError(f"{where}: '{key}' is required")
    return text


def _required_num(rec: Dict, key: str, where: str) -> float:
    value = _num(rec, key)
    if value is None:
        raise ValueError(f"{where}: '{key}' is a required number")
    return value


def _required_date(rec: Dict, key: str, where: str) -> str:
    try:
        value = _date_iso(rec, key)
    except ValueError as exc:
        raise ValueError(f"{where}: {exc}") from None
    if value is None:
        raise ValueError(f"{where}: '{key}' is a required date")
    return value


def _build_property(row: Dict, sheet_row: int, contract_rows: List[Dict],
                    valuation_rows: List[Dict]) -> Dict:
    """Turn one Properties row (plus its related rows) into an inputs config."""
    name = _required_text(row, "Name", f"Properties row {sheet_row}")
    where = f"Properties row {sheet_row} ({name})"
    kind = _canonical_kind(_text(row, "Kind", "investment"), where)
    enabled = _bool(row, "Enabled", True)
    tax_on = _bool(row, "Tax on", kind == "investment")
    currency = _text(row, "Currency", "EUR").upper() or "EUR"
    folder = _text(row, "Folder") or slugify(name) or f"property-{sheet_row}"
    lender = _text(row, "Lender", "sample_lender") or "sample_lender"
    tolerance = _num(row, "Reconcile tolerance")
    tolerance = 300.0 if tolerance is None else float(tolerance)

    cfg: Dict = {
        "meta": {"property_id": folder, "name": name, "kind": kind},
        "strategy_at_refix": "RecalculatePayment",
        "reconcile": {"ok_abs_eur": tolerance},
        "output": {
            "write_excel": True, "write_csv": True, "include_daily_events": True,
            "currency": currency,
        },
    }
    has_actuals = kind != "owned_outright"
    contracts: List[Dict] = []

    if kind != "owned_outright":
        drawdown_date = _required_date(row, "Drawdown date", where)
        first_payment = _required_date(row, "First payment date", where)
        drawdown_amount = _required_num(row, "Drawdown amount", where)
        property_value = _required_num(row, "Property value", where)
        term = int(_num(row, "Term months") or 360)
        growth = _percent(row, "Growth %") or 0.0
        day_raw = _text(row, "Repayment day", "1") or "1"
        repayment_day = day_raw if day_raw.lower() in {"month_end", "eom"} else int(float(day_raw))
        if contract_rows:
            for idx, crow in enumerate(contract_rows, start=1):
                cwhere = f"Contracts row for {name} #{idx}"
                rate = _percent(crow, "Rate %")
                if rate is None:
                    raise ValueError(f"{cwhere}: 'Rate %' is required")
                contract: Dict = {
                    "id": _text(crow, "Contract id", f"C{idx}"),
                    "start_date": _required_date(crow, "Start date", cwhere),
                    "end_date": _date_iso(crow, "End date"),
                    "rate": rate,
                    "rate_type": _text(crow, "Rate type", "fixed") or "fixed",
                    "instalment": _num(crow, "Instalment"),
                }
                over_amt = _num(crow, "Overpayment amount")
                if over_amt:
                    contract["standing_overpayment"] = {
                        "amount": over_amt,
                        "start_date": _date_iso(crow, "Overpayment start") or contract["start_date"],
                        "end_date": _date_iso(crow, "Overpayment end"),
                        "note": "standing overpayment from mortflow.xlsx",
                    }
                contracts.append(contract)
        else:
            rate = _percent(row, "Rate %")
            if rate is None:
                raise ValueError(
                    f"{where}: 'Rate %' is required (or add rows on the Contracts sheet)"
                )
            instalment = _num(row, "Instalment")
            if instalment is None:
                raise ValueError(
                    f"{where}: 'Instalment' is required (or add rows on the Contracts sheet)"
                )
            contracts.append({
                "id": "C1", "start_date": drawdown_date, "end_date": None,
                "rate": rate, "rate_type": _text(row, "Rate type", "fixed") or "fixed",
                "instalment": instalment,
            })
        if contracts[0].get("instalment") is None:
            raise ValueError(f"{where}: the first contract needs an Instalment")
        cfg["loan"] = {
            "property_id": folder, "lender": lender,
            "drawdown_amount": drawdown_amount, "drawdown_date": drawdown_date,
            "total_term_months": term, "property_value": property_value,
            "property_growth_pa": growth, "repayment_day": repayment_day,
            "first_payment_date": first_payment, "contracts": contracts,
        }
        end_date = _date_iso(row, "Model end date") or _add_months(
            date.fromisoformat(drawdown_date), term
        ).isoformat()
    else:
        if not valuation_rows:
            raise ValueError(f"Valuation sheet: add a row for owned-outright property {name!r}")
        vrow = valuation_rows[0]
        vwhere = f"Valuation row for {name}"
        base_date = _required_date(vrow, "Base date", vwhere)
        valuation: Dict = {
            "base_date": base_date,
            "base_value": _required_num(vrow, "Base value", vwhere),
            "growth_pa": _percent(vrow, "Growth %") or 0.0,
        }
        as_of = _date_iso(vrow, "As-of date")
        if as_of:
            valuation["as_of_date"] = as_of
        cost = _num(vrow, "Cost basis")
        if cost is not None:
            valuation["cost_basis_value"] = cost
        cfg["valuation"] = valuation
        end_date = _date_iso(row, "Model end date") or _add_months(
            date.fromisoformat(base_date), 360
        ).isoformat()

    cfg["modelling"] = {"end_date": end_date, "day_count": "ACT/365"}
    if tax_on:
        cfg["tax"] = {
            "enabled": True, "tenancy_file": "tenancy.local.yaml",
            "deductible_percentage_by_year": {"default": 1.0},
            "audit": {"write_monthly": True},
        }
    else:
        cfg["tax"] = {"enabled": False}

    return {
        "name": name, "kind": kind, "folder": folder, "enabled": enabled,
        "tax": tax_on, "currency": currency, "config": cfg,
        "has_actuals": has_actuals, "contract_count": len(contracts),
    }


def _write_model_yaml(path: Path, data: Dict, label: str) -> None:
    """Write a generated model file with a do-not-hand-edit header comment."""
    header = (
        f"# {path.name} - generated from mortflow.xlsx by tools/workbook.py.\n"
        f"# Edit the workbook, not this {label} file: the next import rewrites it.\n"
    )
    path.write_text(
        header + yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


def _write_actuals(path: Path, rows: List[Dict]) -> int:
    """Write the bank rows for one property as actuals.csv; return the count."""
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", "type", "amount", "run_balance"])
        count = 0
        for idx, rec in enumerate(rows, start=1):
            where = f"Actuals row {idx}"
            day = _required_date(rec, "Date", where)
            txn_type = _required_text(rec, "Type", where).strip().title()
            if txn_type not in {"Payment", "Interest", "Drawdown"}:
                raise ValueError(
                    f"{where}: Type must be Payment, Interest or Drawdown (got {txn_type!r})"
                )
            amount = _required_num(rec, "Amount", where)
            run_balance = _num(rec, "Run balance")
            writer.writerow([
                day, txn_type, f"{amount:.2f}",
                "" if run_balance is None else f"{run_balance:.2f}",
            ])
            count += 1
    return count


def _write_tenancy(path: Path, rows: List[Dict]) -> int:
    """Write one property's tenancy rows as tenancy.local.yaml; return the count."""
    tenancies: List[Dict] = []
    for idx, rec in enumerate(rows, start=1):
        where = f"Tenancy row {idx}"
        entry: Dict = {
            "id": _text(rec, "Tenancy id", f"T{idx}"),
            "start": _required_date(rec, "Start", where),
            "end": _date_iso(rec, "End"),
            "rent_amount": _num(rec, "Rent") or 0.0,
            "rent_frequency": _text(rec, "Frequency", "monthly") or "monthly",
            "pay_in_advance": _bool(rec, "Pay in advance", True),
        }
        due_day = _num(rec, "Rent due day")
        if due_day is not None:
            entry["rent_due_day"] = int(due_day)
        deposit = _num(rec, "Deposit")
        if deposit is not None:
            entry["security_deposit"] = deposit
        registered = _bool(rec, "RTB registered", False)
        rtb_number = _text(rec, "RTB number")
        rtb_date = _date_iso(rec, "RTB date")
        if registered or rtb_number or rtb_date:
            entry["rtb"] = {
                "registered": registered,
                "registration_number": rtb_number or None,
                "registration_date": rtb_date,
            }
        tenancies.append(entry)
    _write_model_yaml(path, {"tenancies": tenancies}, "tenancy")
    return len(tenancies)


def _write_lenders(lenders_dir: Path, rows: List[Dict]) -> int:
    """Write one lenders/<key>.local.yaml per Lender-sheet key; return file count."""
    grouped: Dict[str, List[Dict]] = {}
    for rec in rows:
        key = _text(rec, "Lender key")
        if key:
            grouped.setdefault(key, []).append(rec)
    if not grouped:
        return 0
    lenders_dir.mkdir(parents=True, exist_ok=True)
    for key, recs in grouped.items():
        versions = []
        for rec in recs:
            where = f"Lender '{key}'"
            version: Dict = {
                "effective_from": _required_date(rec, "Effective from", where),
                "rationale": "from mortflow.xlsx",
            }
            cap = _percent(rec, "Cap percent %")
            floor = _num(rec, "Cap floor")
            if cap is not None or floor is not None:
                version["overpayment_cap"] = {
                    "basis": "percent_of_monthly_repayment",
                    "percent": cap if cap is not None else 0.0,
                    "floor_eur": floor if floor is not None else 0.0,
                    "rolls_over": False,
                }
            version["breakage"] = {
                "formula": _text(
                    rec, "Breakage formula",
                    "principal_x_rate_differential_x_remaining_years",
                )
            }
            version["payment_date_convention"] = (
                _text(rec, "Payment date convention", "modified_following")
                or "modified_following"
            )
            version["day_count"] = _text(rec, "Day count", "ACT/365") or "ACT/365"
            versions.append(version)
        payload = {
            "lender_id": key,
            "display_name": key.replace("_", " ").title(),
            "rule_versions": versions,
            "money_market_rates": [],
        }
        target = lenders_dir / f"{key}.local.yaml"
        target.write_text(
            "# Private lender rulebook generated from mortflow.xlsx (git-ignored).\n"
            + yaml.safe_dump(payload, sort_keys=False),
            encoding="utf-8",
        )
    return len(grouped)


def compile_workbook(xlsx_path: Path, data_dir: Path) -> Dict[str, int]:
    """Compile a filled-in mortflow.xlsx into portfolio/inputs/actuals files."""
    xlsx_path = Path(xlsx_path)
    data_dir = Path(data_dir)
    if not xlsx_path.is_file():
        raise FileNotFoundError(f"workbook not found: {xlsx_path}")
    wb = load_workbook(xlsx_path, data_only=True)
    if "Properties" not in wb.sheetnames:
        raise ValueError(f"{xlsx_path.name}: no 'Properties' sheet (use the template)")

    def _rows(sheet: str) -> List[Dict]:
        return _read_sheet(wb[sheet]) if sheet in wb.sheetnames else []

    property_rows = _rows("Properties")
    if not property_rows:
        raise ValueError(f"{xlsx_path.name}: the Properties sheet has no rows")
    related = {
        name: _rows(name)
        for name in ("Contracts", "Valuation", "Actuals", "Tenancy")
    }
    lender_rows = _rows("Lender")

    def _group(records: List[Dict]) -> Dict[str, List[Dict]]:
        grouped: Dict[str, List[Dict]] = {}
        for rec in records:
            key = _text(rec, "Property")
            if key:
                grouped.setdefault(key, []).append(rec)
        return grouped

    grouped = {name: _group(records) for name, records in related.items()}
    built: List[Dict] = []
    names: List[str] = []
    for idx, row in enumerate(property_rows):
        sheet_row = idx + 2
        name = _required_text(row, "Name", f"Properties row {sheet_row}")
        if name in names:
            raise ValueError(f"Properties row {sheet_row}: duplicate Name {name!r}")
        names.append(name)
        built.append(_build_property(
            row, sheet_row,
            grouped["Contracts"].get(name, []),
            grouped["Valuation"].get(name, []),
        ))
    known = set(names)
    for sheet_name, groups in grouped.items():
        for ref in groups:
            if ref not in known:
                raise ValueError(
                    f"{sheet_name} sheet: rows refer to property {ref!r}, which is not "
                    "a Name on the Properties sheet"
                )

    existing_name = "My Portfolio"
    existing_portfolio = data_dir / "portfolio.yaml"
    if existing_portfolio.is_file():
        try:
            existing = yaml.safe_load(existing_portfolio.read_text(encoding="utf-8")) or {}
            if isinstance(existing, dict) and existing.get("portfolio_name"):
                existing_name = str(existing["portfolio_name"])
        except yaml.YAMLError:
            pass

    data_dir.mkdir(parents=True, exist_ok=True)
    counts = {
        "properties": len(built), "actuals_rows": 0, "tenancy_rows": 0,
        "contracts": 0, "lender_files": 0,
    }
    portfolio_props: List[Dict] = []
    for item in built:
        folder_dir = data_dir / item["folder"]
        folder_dir.mkdir(parents=True, exist_ok=True)
        _write_model_yaml(folder_dir / "inputs.yaml", item["config"], "inputs")
        entry: Dict = {
            "name": item["name"], "property_kind": item["kind"],
            "inputs": f"{item['folder']}/inputs.yaml",
        }
        if item["has_actuals"]:
            entry["actuals"] = f"{item['folder']}/actuals.csv"
            counts["actuals_rows"] += _write_actuals(
                folder_dir / "actuals.csv", grouped["Actuals"].get(item["name"], [])
            )
        entry.update({
            "enabled": item["enabled"], "out_dir": item["folder"],
            "tax_enabled": item["tax"],
        })
        portfolio_props.append(entry)
        counts["contracts"] += item["contract_count"]
        if item["tax"]:
            # Always write the tenancy file for a tax-on property: an empty list
            # keeps the run going and the doctor warns that no tenancies exist.
            trows = grouped["Tenancy"].get(item["name"], [])
            counts["tenancy_rows"] += _write_tenancy(
                folder_dir / "tenancy.local.yaml", trows
            )

    counts["lender_files"] = _write_lenders(data_dir / "lenders", lender_rows)
    sample_lender = data_dir / "lenders" / "sample_lender.yaml"
    if counts["lender_files"] == 0 and not sample_lender.exists() and _SAMPLE_LENDER.exists():
        sample_lender.parent.mkdir(parents=True, exist_ok=True)
        sample_lender.write_text(_SAMPLE_LENDER.read_text(encoding="utf-8"), encoding="utf-8")
        counts["lender_seeded"] = 1

    _write_model_yaml(
        data_dir / "portfolio.yaml",
        {"portfolio_name": existing_name, "properties": portfolio_props},
        "portfolio",
    )
    return counts


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entry point: `template` writes the workbook, `import` compiles it."""
    parser = argparse.ArgumentParser(
        description="Create or import the mortflow Excel input workbook (mortflow.xlsx)."
    )
    sub = parser.add_subparsers(dest="command")
    p_template = sub.add_parser("template", help="write a fresh mortflow.xlsx template")
    p_template.add_argument("--file", type=Path, default=None)
    p_template.add_argument("--data", type=Path, default=None)
    p_template.add_argument("--force", action="store_true", help="overwrite an existing workbook")
    p_import = sub.add_parser("import", help="compile mortflow.xlsx into model files")
    p_import.add_argument("--file", type=Path, default=None)
    p_import.add_argument("--data", type=Path, default=None)
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 2

    if args.data is not None:
        data_dir = args.data.expanduser().resolve()
        file_path = (
            args.file.expanduser().resolve() if args.file is not None
            else data_dir / XLSX_FILENAME
        )
    elif args.file is not None:
        file_path = args.file.expanduser().resolve()
        data_dir = file_path.parent
    else:
        data_dir = resolve_data_dir()
        file_path = data_dir / XLSX_FILENAME

    if args.command == "template":
        if file_path.exists() and not args.force:
            print(
                f"[workbook] {file_path} already exists; pass --force to overwrite",
                file=sys.stderr,
            )
            return 1
        write_template(file_path)
        print(f"[workbook] wrote {file_path}")
        print("Next: fill the yellow cells, then run:  python -m mortflow run")
        return 0

    try:
        counts = compile_workbook(file_path, data_dir)
    except (ValueError, FileNotFoundError) as exc:
        print(f"[workbook] {file_path.name} could not be imported: {exc}", file=sys.stderr)
        return 1
    print(
        f"[workbook] imported {file_path.name}: {counts['properties']} properties, "
        f"{counts['contracts']} contracts, {counts['actuals_rows']} bank rows, "
        f"{counts['tenancy_rows']} tenancy rows -> {data_dir}"
    )
    print("Next: python -m mortflow check   then   python -m mortflow run")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())









