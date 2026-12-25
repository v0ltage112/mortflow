# tools/portfolio.py
"""
Portfolio runner: run the engine once per property and roll up a summary.

Finance-readable summary
------------------------
This is the one button that runs every property in the portfolio and collects a
single side-by-side summary. It reads portfolio.yaml (the list of properties and
their on/off switches), runs the same python -m src.engine that a person would
run by hand per property, and gathers one headline row per property into a CSV
and a formatted Excel workbook. Every property is discovered from portfolio.yaml
alone; adding or removing a property is a config change, never a code change.

Technical summary
-----------------
``main()`` reads the portfolio, runs the engine CLI once per enabled property,
reads the per-property CSVs back to build one locked summary row (mortgage or
valuation-only) and writes ``portfolio_summary.csv``, the per-currency totals
CSV and the summary workbook. Aggregation and presentation only; it changes no
modelled figure.
"""
from __future__ import annotations
import argparse
import datetime as _dt
import sys
from pathlib import Path
from typing import Dict, List, Optional
import pandas as pd
import yaml
from openpyxl.styles import Font

from src.engine import load_inputs_with_raw
from src.engine.cli import run_property
from src.metrics import compute_baseline_kpis
# One canonical slugify lives in the engine, so the workbook slug and this
# output-folder slug are produced by the same function; the lenient date parser
# is likewise shared with the KPI layer.
from src.engine.helpers import slugify, try_ensure_date
# The canonical "no mortgage" test lives with the kind taxonomy, so the engine,
# the tools and the tests cannot drift apart on what a valuation-only property is.
from src.engine.kinds import is_valuation_only_entry
# The single implementation of "format named columns on a worksheet" lives in
# the engine's report module, so this rollup and the engine workbook agree.
from src.engine.report import format_columns
# Output root and per-property paths come from the config layer instead of
# being assumed relative to the current working directory.
from src.paths import PORTFOLIO_OUT_DIRNAME, resolve_data_dir, resolve_out_dir, resolve_relative
from tools.summary_page import write_output_guide, write_summary_page

# Default CSV sub-folder for the top-level portfolio rollup.
DEFAULT_CSV_SUBDIR = "csv"

# Locked final column order for the rollup. Adding a column
# here is a deliberate, tested change; every row is reindexed onto this exact
# list, so a row that omits a column (a valuation-only property has no loan
# columns) is padded with a blank rather than silently shifting the others.
# The three overpayment-cap columns are surfaced right after the
# current overpayment, moving the lock from 18 to 21 columns.
LOCKED_SUMMARY_COLUMNS = [
    "as_of_date",
    "property_name", "property_kind", "tax_enabled", "currency",
    "current_balance", "property_value", "native_value", "ltv", "current_annual_rate",
    "contractual_payment", "current_overpayment",
    "overpayment_cap_allowance", "overpayment_cap_headroom", "overpayment_cap_flag",
    "total_overpaid_to_date",
    "total_difference", "overpayment_mismatch_months",
    "payoff_date", "current_year_interest", "tax_deductible_interest",
]

# Column order for the per-currency totals file. One row per
# currency present among the enabled properties.
CURRENCY_TOTALS_COLUMNS = [
    "currency", "property_count", "total_native_value", "total_current_balance",
    "total_overpaid_to_date", "total_current_year_interest", "total_tax_deductible_interest",
]


def load_portfolio(p: Path) -> Dict:
    """Read portfolio.yaml into a dict and check it carries a properties list.

    A missing 'properties' list is a hard error: without it there would be
    nothing to run. This raises ValueError rather than using an assert, because
    assert statements are stripped under ``python -O`` and the check would then
    silently disappear.
    """
    raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("properties"), list):
        raise ValueError(
            f"portfolio.yaml at {p} is missing a 'properties' list; "
            "add a top-level 'properties:' list of property entries"
        )
    return raw


def order_portfolio_entries(entries: List[Dict]) -> List[Dict]:
    """Return portfolio entries in their declared run order.

    Finance note: a portfolio can declare an explicit run order with a
    ``sequence:`` integer on each entry (lowest first). Without any
    ``sequence:`` key the file order is kept exactly as it is today, so
    existing portfolios behave unchanged. Once any entry declares a sequence,
    the sequenced entries run first in sequence order and any unsequenced
    entries follow in file order; ties keep file order.

    A non-integer sequence is a config error and raises, so a typo such as
    ``sequence: first`` cannot silently reorder the run.
    """
    if not any(entry.get("sequence") is not None for entry in entries):
        # No explicit ordering declared: file order is the sequence (unchanged).
        return list(entries)

    def _sequence_of(entry: Dict) -> int:
        raw = entry["sequence"]
        try:
            return int(raw)
        except (TypeError, ValueError):
            raise ValueError(
                f"portfolio entry {entry.get('name', '?')!r} has sequence {raw!r}; "
                "use a whole number (lower runs first)"
            )

    # Validate every declared sequence up front so a typo fails loudly.
    for entry in entries:
        if entry.get("sequence") is not None:
            _sequence_of(entry)

    def _sort_key(pair):
        index, entry = pair
        if entry.get("sequence") is None:
            return (1, 0, index)
        return (0, _sequence_of(entry), index)

    return [entry for _index, entry in sorted(enumerate(entries), key=_sort_key)]


def run_engine_cli(inputs_path: Path, actuals_path: Optional[Path], out_dir: Path) -> None:
    """Run one property through the engine in-process and write its files.

    Finance note: this used to shell out to ``python -m src.engine`` per
    property. Calling the same entry function in-process produces identical
    files (same writer code) without paying for a new Python interpreter and a
    pandas import on every property, and any config error surfaces directly
    instead of inside a child traceback. A valuation-only property has no bank
    loan to reconcile, so actuals_path is None and the engine takes its
    no-mortgage valuation-only path.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    run_property(inputs_path, actuals_path, out_dir)


def _friendly_stop(name: str, exc: Exception) -> None:
    """Print a plain-English failure line for one property and stop cleanly."""
    print(f"[portfolio] '{name}' could not run: {exc}", file=sys.stderr)
    print(
        "[portfolio] run  python -m mortflow check  to list what to fix, then run again.",
        file=sys.stderr,
    )
    raise SystemExit(1)


# ---- Shared coercion helpers -------------------------------------------------

def _to_date(value) -> Optional[_dt.date]:
    """Coerce a date-like value (date, Timestamp, or ISO string) to a date.

    Returns None for anything unreadable as a date, so every caller can treat a
    missing or malformed date as 'unknown' rather than crashing. Delegates to
    the shared lenient parser ``engine.helpers.try_ensure_date``.
    """
    return try_ensure_date(value)


def _count_true(series: pd.Series) -> int:
    """Count truthy flags in a column that may be bool, numeric, or text.

    A CSV round-trip can surface 'True'/'False' strings instead of real bools,
    so this coerces both shapes to one integer count.
    """
    filled = series.fillna(False)
    if filled.dtype == bool:
        return int(filled.sum())
    text = filled.astype(str).str.strip().str.lower()
    return int(text.isin(["true", "1", "yes"]).sum())


def _is_eur_currency(currency) -> bool:
    """Return True when a property reports in euro, the rollup's base currency.

    A missing or blank currency is treated as euro, matching the engine's own
    default, so an existing euro property behaves exactly as before this
    function existed.
    """
    return str(currency or "EUR").strip().upper() == "EUR"


def _derive_as_of(csv_dir: Path, inputs_path: Path, raw: Optional[dict] = None) -> Optional[_dt.date]:
    """Return the deterministic 'as-of' date the current snapshot is taken at.

    Mirrors the engine CLI: start from the newest reconciled bank actual, then
    prefer a newer portal snapshot date from reconcile.snapshots when one
    exists. Returns None when neither source is available, and the caller
    falls back to the final monthly row. ``raw`` is the already-parsed inputs
    mapping when the caller has it; omitted, the file is read here.
    """
    as_of: Optional[_dt.date] = None
    reconcile_csv = csv_dir / "reconcile.csv"
    if reconcile_csv.exists():
        rec = pd.read_csv(reconcile_csv, parse_dates=["bank_date"])
        if "model_balance" in rec.columns:
            rec = rec.dropna(subset=["model_balance"])
        if not rec.empty and "bank_date" in rec.columns:
            as_of = _to_date(rec["bank_date"].max())
    if raw is None:
        try:
            raw = yaml.safe_load(Path(inputs_path).read_text(encoding="utf-8"))
        except Exception:
            raw = {}
    snaps = ((raw or {}).get("reconcile") or {}).get("snapshots") or []
    snap_dates = [d for d in (_to_date(s.get("date")) for s in snaps) if d is not None]
    if snap_dates:
        latest_snap = max(snap_dates)
        if as_of is None or latest_snap > as_of:
            as_of = latest_snap
    return as_of


def _current_row(monthly: pd.DataFrame, as_of: Optional[_dt.date]) -> pd.Series:
    """Return the last monthly row on or before the as-of date (the live position).

    The schedule projects all the way to payoff, so its final row is the
    payoff month, not 'now'. Falls back to the final row when as_of is
    unknown.
    """
    if as_of is not None and "month_start" in monthly.columns:
        month_starts = monthly["month_start"].apply(_to_date)
        mask = month_starts.apply(lambda d: d is not None and d <= as_of)
        if mask.any():
            return monthly.loc[mask].iloc[-1]
    return monthly.iloc[-1]


def _tax_deductible_for_year(csv_dir: Path, year: Optional[int]) -> Optional[float]:
    """Return the Section 97 allowable interest for a year from tax_year.csv.

    A missing file, missing column, or absent year returns None so the column
    blanks gracefully rather than guessing.
    """
    if year is None:
        return None
    tax_csv = csv_dir / "tax_year.csv"
    if not tax_csv.exists():
        return None
    tax = pd.read_csv(tax_csv)
    if "year" not in tax.columns or "allowable_interest_s97" not in tax.columns:
        return None
    hit = tax.loc[tax["year"] == year]
    if hit.empty:
        return None
    value = hit.iloc[0]["allowable_interest_s97"]
    return float(value) if pd.notna(value) else None


# ---- XLSX formatting helpers (lightweight, values-only) ----------------------

def fmt_money(ws, col_name):
    """Apply a euro money format to a named column, if it is present."""
    format_columns(ws, [(col_name, "\u20ac#,##0.00")])


def fmt_pct(ws, col_name):
    """Apply a percent format to a named column, if it is present."""
    format_columns(ws, [(col_name, "0.00%")])


def fmt_date(ws, col_name):
    """Apply an ISO date format to a named column, if it is present."""
    format_columns(ws, [(col_name, "yyyy-mm-dd")])


def fmt_number(ws, col_name):
    """Apply a plain thousands-separated number format, with no currency symbol.

    Used for a column that can hold more than one currency across rows
    (native_value, and every column on the per-currency totals sheet), where a
    single money symbol would misstate the unit. The adjacent currency column
    carries the unit instead.
    """
    format_columns(ws, [(col_name, "#,##0.00")])


def write_summary_xlsx(df: pd.DataFrame, path: Path, totals: Optional[pd.DataFrame] = None):
    """Write the portfolio summary, and an optional per-currency totals sheet, to Excel.

    This is the one-look portfolio sheet: bold header, autofilter, table
    stripes, and money / percent / date / number formats so the rolled-up
    numbers read cleanly. When totals is given, a second
    "Totals by currency" sheet is added, so the EUR aggregate (Property A and
    B) and the PKR aggregate (Property C) are visible side by side without
    ever being added into one mixed-currency figure.
    """
    with pd.ExcelWriter(path, engine="openpyxl") as xl:
        df.to_excel(xl, index=False, sheet_name="Portfolio")
        ws = xl.sheets["Portfolio"]

        for cell in ws[1]:
            cell.font = Font(bold=True)
        ws.auto_filter.ref = ws.dimensions
        for col in range(1, ws.max_column + 1):
            ws.column_dimensions[ws.cell(row=1, column=col).column_letter].width = 24

        try:
            from openpyxl.worksheet.table import Table, TableStyleInfo
            ref = f"A1:{ws.cell(row=1, column=ws.max_column).column_letter}{ws.max_row}"
            tbl = Table(displayName="TblPortfolio", ref=ref)
            tbl.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True)
            ws.add_table(tbl)
        except Exception:
            pass

        # The two euro overpayment-cap columns join the money
        # set; overpayment_cap_flag is text and needs no number format.
        money_cols = [
            "current_balance", "property_value", "contractual_payment",
            "current_overpayment", "overpayment_cap_allowance", "overpayment_cap_headroom",
            "total_overpaid_to_date", "total_difference",
            "current_year_interest", "tax_deductible_interest",
        ]
        pct_cols = ["ltv", "current_annual_rate"]
        date_cols = ["as_of_date", "payoff_date"]
        # native_value can hold more than one currency across rows, so it gets
        # a plain number, not a fixed money symbol.
        number_cols = ["native_value"]

        for c in money_cols:
            fmt_money(ws, c)
        for c in pct_cols:
            fmt_pct(ws, c)
        for c in date_cols:
            fmt_date(ws, c)
        for c in number_cols:
            fmt_number(ws, c)

        if totals is not None and not totals.empty:
            totals.to_excel(xl, index=False, sheet_name="Totals by currency")
            ws_t = xl.sheets["Totals by currency"]
            for cell in ws_t[1]:
                cell.font = Font(bold=True)
            ws_t.auto_filter.ref = ws_t.dimensions
            for col in range(1, ws_t.max_column + 1):
                ws_t.column_dimensions[ws_t.cell(row=1, column=col).column_letter].width = 26
            for c in [
                "total_native_value", "total_current_balance",
                "total_overpaid_to_date", "total_current_year_interest",
                "total_tax_deductible_interest",
            ]:
                fmt_number(ws_t, c)


# ---- Summary-row helpers -----------------------------------------------------

def _is_valuation_only(p: Dict) -> bool:
    """Decide whether a portfolio entry runs the no-mortgage valuation-only path.

    A missing actuals line is the primary signal (it is what makes the engine
    omit the loan path); an explicit owned-outright kind is also accepted.
    Delegates to the canonical ``kinds.is_valuation_only_entry``.
    """
    return is_valuation_only_entry(p)


def _finalize_currency_fields(row: Dict, currency) -> Dict:
    """Tag a rollup row with its reporting currency and a currency-pure native value.

    property_value is a euro column; summing it must never mix currencies, so
    it is filled only for a euro property. native_value carries the same
    figure in the property's own reporting currency for every property, euro
    or not, so a non-euro property's real value is still visible on its own
    row without ever risking a cross-currency sum. Grouping by currency and
    summing native_value within each group (build_currency_totals) is the
    only currency-safe way to total this figure across more than one
    property.
    """
    native_value = row.get("property_value")
    row["currency"] = str(currency or "EUR").strip().upper()
    row["native_value"] = native_value
    if not _is_eur_currency(currency):
        row["property_value"] = None
    return row


def build_currency_totals(df: pd.DataFrame) -> pd.DataFrame:
    """Return one aggregate row per currency, so a total never mixes currencies.

    This is the only place the rollup produces a summed total. Grouping by
    currency before summing is what keeps a PKR property's value out of the
    euro aggregate: the EUR row totals every euro property's native_value; the
    PKR row totals every PKR property's native_value, separately.
    """
    if df.empty:
        return pd.DataFrame(columns=CURRENCY_TOTALS_COLUMNS)
    groups = []
    for currency, group in df.groupby("currency", dropna=False):
        groups.append({
            "currency": currency,
            "property_count": int(len(group)),
            "total_native_value": float(group["native_value"].fillna(0.0).sum()),
            "total_current_balance": float(group["current_balance"].fillna(0.0).sum()),
            "total_overpaid_to_date": float(group["total_overpaid_to_date"].fillna(0.0).sum()),
            "total_current_year_interest": float(group["current_year_interest"].fillna(0.0).sum()),
            "total_tax_deductible_interest": float(group["tax_deductible_interest"].fillna(0.0).sum()),
        })
    return pd.DataFrame(groups).reindex(columns=CURRENCY_TOTALS_COLUMNS)


def _mortgage_summary_row(
    monthly: pd.DataFrame,
    events: pd.DataFrame,
    prop_inputs,
    csv_dir: Path,
    inputs_path: Path,
    name: str,
    kind: str,
    tax_enabled: bool,
    currency: str,
    raw_cfg: Optional[dict] = None,
) -> Dict:
    """Build one locked portfolio-summary row for a mortgage-bearing property.

    Currency and native_value are added by
    _finalize_currency_fields at the end, so a mortgage property is tagged the
    same way a valuation-only property is, rather than assuming euro silently.

    The live-position overpayment-cap state is read straight off
    the current monthly snapshot row: overpayment_cap_allowance and
    overpayment_cap_headroom from the monthly euro columns, and
    overpayment_cap_flag as the label the engine already computed (the rollup
    never re-applies the threshold).

    ``raw_cfg`` is the already-parsed inputs mapping when the caller has it, so
    the snapshot lookup does not re-read the config file.
    """
    as_of = _derive_as_of(csv_dir, inputs_path, raw_cfg)
    current = _current_row(monthly, as_of)

    current_month = _to_date(current.get("month_start"))
    current_year = as_of.year if as_of is not None else (current_month.year if current_month else None)

    try:
        kpis = compute_baseline_kpis(prop_inputs, monthly, events)
    except TypeError:
        kpis = compute_baseline_kpis(monthly)
    payoff_date = kpis.get("payoff_date")

    if as_of is not None and "month_start" in monthly.columns:
        month_starts = monthly["month_start"].apply(_to_date)
        to_date_mask = month_starts.apply(lambda d: d is not None and d <= as_of)
        total_overpaid_to_date = float(monthly.loc[to_date_mask, "overpayment"].fillna(0.0).sum())
    elif "overpayment" in monthly.columns:
        total_overpaid_to_date = float(monthly["overpayment"].fillna(0.0).sum())
    else:
        total_overpaid_to_date = None

    current_year_interest = None
    if current_year is not None and "posting_year" in monthly.columns and "interest_used" in monthly.columns:
        year_mask = monthly["posting_year"] == current_year
        current_year_interest = float(monthly.loc[year_mask, "interest_used"].fillna(0.0).sum())

    total_difference = float(monthly["difference"].fillna(0.0).sum()) if "difference" in monthly.columns else None
    mismatch_months = _count_true(monthly["overpayment_mismatch"]) if "overpayment_mismatch" in monthly.columns else None

    tax_deductible_interest = _tax_deductible_for_year(csv_dir, current_year) if tax_enabled else None

    def _cell(col: str) -> Optional[float]:
        """Read a numeric cell from the current snapshot row as a float or None."""
        if col not in current.index:
            return None
        value = current[col]
        return float(value) if pd.notna(value) else None

    def _flag(col: str) -> Optional[str]:
        """Read a text flag from the current snapshot row as a str or None.

        The overpayment-cap flag is text (ok / approaching / breached) and is a
        pandas null in a month with no resolvable allowance, so a NaN reads
        back as None rather than the string 'nan'.
        """
        if col not in current.index:
            return None
        value = current[col]
        if value is None:
            return None
        if not isinstance(value, str) and pd.isna(value):
            return None
        return str(value)

    row = {
        "as_of_date": as_of,
        "property_name": name,
        "property_kind": kind,
        "tax_enabled": tax_enabled,
        "current_balance": _cell("model_eom_balance"),
        "property_value": _cell("property_value"),
        "ltv": _cell("ltv_model_eom"),
        "current_annual_rate": _cell("annual_rate"),
        "contractual_payment": _cell("contractual"),
        "current_overpayment": _cell("overpayment"),
        # The live-position overpayment-cap state, read straight
        # off the current monthly snapshot row (the flag is computed once in the
        # engine, so the rollup only surfaces it).
        "overpayment_cap_allowance": _cell("overpayment_cap_allowance_eur"),
        "overpayment_cap_headroom": _cell("overpayment_cap_headroom_eur"),
        "overpayment_cap_flag": _flag("overpayment_cap_flag"),
        "total_overpaid_to_date": total_overpaid_to_date,
        "total_difference": total_difference,
        "overpayment_mismatch_months": mismatch_months,
        "payoff_date": _to_date(payoff_date),
        "current_year_interest": current_year_interest,
        "tax_deductible_interest": tax_deductible_interest,
    }
    return _finalize_currency_fields(row, currency)


def _derive_valuation_as_of(inputs_path: Path, raw: Optional[dict] = None) -> Optional[_dt.date]:
    """Return the deterministic as-of date for a valuation-only property.

    A valuation-only property has no bank feed, so there is no observed
    "latest actual" to anchor the snapshot the way ``_derive_as_of`` does for a
    mortgage property. The date therefore comes from the property's own config,
    in this order:

    1. ``valuation.as_of_date`` when set (explicit and deterministic).
    2. ``modelling.end_date``, the projection horizon (deterministic fallback).

    Returns None only when neither is available, in which case the caller falls
    back to the final schedule row and its own month.

    This replaces an earlier ``date.today()`` call. That call made the rollup,
    and therefore the golden master, change every day: the locked
    ``portfolio_summary.csv`` fixture drifted as soon as the wall clock moved
    past the date it was captured on. Deriving the date from config keeps the
    output reproducible on any machine on any day.
    """
    if raw is None:
        try:
            raw = yaml.safe_load(Path(inputs_path).read_text(encoding="utf-8"))
        except Exception:
            # A missing or malformed inputs file is not fatal here: the caller
            # falls back to the final schedule row.
            raw = {}
    raw = raw or {}
    # An explicit valuation.as_of_date wins; otherwise use the modelling horizon.
    as_of = _to_date((raw.get("valuation") or {}).get("as_of_date"))
    if as_of is not None:
        return as_of
    return _to_date((raw.get("modelling") or {}).get("end_date"))


def _valuation_summary_row(
    csv_dir: Path,
    name: str,
    kind: str,
    tax_enabled: bool,
    currency: str,
    as_of: Optional[_dt.date] = None,
) -> Dict:
    """Build one locked portfolio-summary row for a valuation-only property.

    Property_value is always set to the native figure here; the currency guard
    lives in _finalize_currency_fields, which every row (mortgage or
    valuation-only) passes through the same way.

    A valuation-only property has no loan, so the three
    overpayment-cap columns are simply omitted here and the reindex fills them
    blank, exactly like every other loan-only column.

    Determinism (BACKLOG-001): ``as_of`` is supplied by the caller from
    ``_derive_valuation_as_of`` (config-driven), never from the wall clock. The
    snapshot is the last schedule month on or before ``as_of``. When ``as_of``
    is None the final schedule row is used and its own month becomes the
    reported date, so the row is still fully deterministic.
    """
    val_csv = csv_dir / "valuation_schedule.csv"
    if not val_csv.exists():
        raise FileNotFoundError(f"Expected valuation CSV missing: {val_csv}")
    sched = pd.read_csv(val_csv, parse_dates=["month_start"])
    month_starts = sched["month_start"].apply(_to_date)
    if as_of is not None:
        # Snapshot at the last month on or before the configured as-of date.
        mask = month_starts.apply(lambda d: d is not None and d <= as_of)
        current = sched.loc[mask].iloc[-1] if mask.any() else sched.iloc[-1]
        snapshot_date = as_of
    else:
        # No configured date: use the final schedule row and its own month.
        current = sched.iloc[-1]
        snapshot_date = _to_date(current["month_start"])
    native_value = float(current["property_value"])

    row: Dict = {
        "as_of_date": snapshot_date,
        "property_name": name,
        "property_kind": kind,
        "tax_enabled": tax_enabled,
        "property_value": native_value,
    }
    return _finalize_currency_fields(row, currency)


# ---- Plain-English summary page data -----------------------------------------

def _remove_legacy_portfolio_reports(out_root: Path, rollup_subdir: str, rollup_root: Path) -> None:
    """Delete rollup files an older version wrote at the output root.

    Best-effort tidy-up so a first run after the layout change leaves one copy
    of each report. Never touches the new portfolio/ folder itself.
    """
    legacy_dir = (out_root / rollup_subdir) if rollup_subdir else out_root
    if legacy_dir.resolve() != rollup_root.resolve():
        for name in ("portfolio_summary.csv", "portfolio_totals_by_currency.csv"):
            target = legacy_dir / name
            if target.is_file():
                target.unlink()
        if legacy_dir.is_dir():
            try:
                legacy_dir.rmdir()  # only removes the old csv/ folder when empty
            except OSError:
                pass
    legacy_book = out_root / "portfolio_summary.xlsx"
    if legacy_book.is_file():
        legacy_book.unlink()


def _page_links(out_root: Path, out_dir: Path, csv_dir: Path, workbook_name: str,
                is_mortgage: bool, tax_enabled: bool) -> List[Dict[str, str]]:
    """Return the workbook and CSV links shown on a property's HTML card."""
    def _rel(path: Path) -> str:
        try:
            return path.resolve().relative_to(out_root.resolve()).as_posix()
        except ValueError:
            return path.name

    links: List[Dict[str, str]] = []
    workbook = out_dir / workbook_name
    if workbook.is_file():
        links.append({"label": "Open the Excel workbook", "href": _rel(workbook)})
    if is_mortgage:
        for label, name in (("Monthly table (CSV)", "schedule_monthly.csv"),
                            ("Bank comparison (CSV)", "reconcile.csv")):
            target = csv_dir / name
            if target.is_file():
                links.append({"label": label, "href": _rel(target)})
        if tax_enabled and (csv_dir / "tax_year.csv").is_file():
            links.append({"label": "Tax by year (CSV)", "href": _rel(csv_dir / "tax_year.csv")})
    else:
        valuation = csv_dir / "valuation_schedule.csv"
        if valuation.is_file():
            links.append({"label": "Value over time (CSV)", "href": _rel(valuation)})
    return links


def _workbook_name(out_dir: Path, slug: str) -> str:
    """Return the per-property workbook name (first *_model.xlsx, else a default)."""
    models = sorted(out_dir.glob("*_model.xlsx"))
    return models[0].name if models else f"{slug}_model.xlsx"


def _bank_check_for(csv_dir: Path, tolerance: float) -> Dict:
    """Summarise the model-vs-bank reconcile gap for the plain-English page."""
    rec_path = csv_dir / "reconcile.csv"
    if not rec_path.exists():
        return {"status": "none"}
    try:
        rec = pd.read_csv(rec_path)
    except Exception:
        return {"status": "none"}
    if "diff_model_minus_bank" not in rec.columns:
        return {"status": "none"}
    diffs = pd.to_numeric(rec["diff_model_minus_bank"], errors="coerce").dropna().abs()
    if diffs.empty:
        return {"status": "none"}
    worst = float(diffs.max())
    return {
        "status": "ok" if worst <= float(tolerance) + 1e-9 else "check",
        "worst": worst,
        "tolerance": float(tolerance),
    }


# ---- Main --------------------------------------------------------------------

def main(argv=None):
    """Run every enabled property and write the rolled-up portfolio summary.

    Reads portfolio.yaml, runs each switched-on property through the engine,
    and gathers one headline row per property. Every property in the run is
    discovered from portfolio.yaml; nothing here names a specific property.
    ``argv`` defaults to the process arguments; passing a list lets the unified
    ``python -m mortflow run`` entry point and tests drive the CLI directly.
    """
    ap = argparse.ArgumentParser(description="Portfolio runner (delegates to engine CLI per property)")
    ap.add_argument(
        "--portfolio",
        type=Path,
        default=None,
        help="Path to portfolio.yaml (default: portfolio.yaml in the configured data folder)",
    )
    ap.add_argument("--out", type=Path, default=None, help="Root output folder (overrides config)")
    ap.add_argument("--only", type=str, default=None, help="Run only this property name (exact match)")
    args = ap.parse_args(argv)

    portfolio_path = (
        Path(args.portfolio)
        if args.portfolio is not None
        else resolve_data_dir() / "portfolio.yaml"
    )
    if not portfolio_path.is_file():
        ap.error(f"portfolio file not found: {portfolio_path}")

    port = load_portfolio(portfolio_path)
    # Optional explicit run order (`sequence:` per entry); file order otherwise.
    props = order_portfolio_entries(port["properties"])
    if args.only:
        props = [p for p in props if str(p.get("name", "")) == args.only]

    out_root = resolve_out_dir(str(args.out) if args.out is not None else None)
    out_root.mkdir(parents=True, exist_ok=True)

    rows: List[Dict] = []
    page_entries: List[Dict] = []
    folders: List[str] = []
    for p in props:
        if not p.get("enabled", False):
            continue

        name = str(p["name"])
        kind = str(p.get("property_kind", ""))
        tax_enabled = bool(p.get("tax_enabled", False))
        inputs_path = resolve_relative(portfolio_path, p["inputs"])
        slug = p.get("out_dir") or slugify(name)
        out_dir = out_root / slug
        if out_dir.name not in folders:
            folders.append(out_dir.name)

        try:
            prop_inputs, raw_cfg = load_inputs_with_raw(inputs_path)
        except (ValueError, FileNotFoundError) as exc:
            _friendly_stop(name, exc)
        # One source of truth: when the portfolio entry omits kind or tax, take
        # them from the inputs meta block instead of defaulting to blank/false.
        if prop_inputs.meta is not None:
            if not kind:
                kind = prop_inputs.meta.kind
            if "tax_enabled" not in p:
                tax_enabled = bool(prop_inputs.meta.tax_enabled)
        csv_subdir = prop_inputs.output.csv_subdir
        csv_dir = (out_dir / csv_subdir) if csv_subdir else out_dir
        currency = prop_inputs.output.currency

        if _is_valuation_only(p):
            try:
                run_engine_cli(inputs_path, None, out_dir)
            except (ValueError, FileNotFoundError) as exc:
                _friendly_stop(name, exc)
            # Determinism (BACKLOG-001): the as-of date comes from the property's
            # own config, not the wall clock, so the rollup is reproducible.
            val_as_of = _derive_valuation_as_of(inputs_path, raw_cfg)
            row = _valuation_summary_row(csv_dir, name, kind, tax_enabled, currency, val_as_of)
            rows.append(row)
            page_entries.append({
                "name": name,
                "kind": kind,
                "currency": currency,
                "as_of": row.get("as_of_date"),
                "is_mortgage": False,
                "native_value": row.get("native_value"),
                "tax_enabled": tax_enabled,
                "links": _page_links(
                    out_root, out_dir, csv_dir,
                    _workbook_name(out_dir, slug), False, tax_enabled,
                ),
            })
            continue

        actuals_path = resolve_relative(portfolio_path, p["actuals"])

        try:
            run_engine_cli(inputs_path, actuals_path, out_dir)
        except (ValueError, FileNotFoundError) as exc:
            _friendly_stop(name, exc)

        monthly_csv = csv_dir / "schedule_monthly.csv"
        events_csv = csv_dir / "events_daily.csv"
        if not monthly_csv.exists():
            raise FileNotFoundError(f"Expected monthly CSV missing: {monthly_csv}")
        monthly = pd.read_csv(
            monthly_csv,
            parse_dates=["month_start", "payment_date", "posting_date"],
        )
        events = pd.read_csv(events_csv, parse_dates=["date"]) if events_csv.exists() else pd.DataFrame()

        row = _mortgage_summary_row(
            monthly, events, prop_inputs, csv_dir, inputs_path, name, kind, tax_enabled, currency,
            raw_cfg=raw_cfg,
        )
        rows.append(row)
        page_entries.append({
            "name": name,
            "kind": kind,
            "currency": currency,
            "as_of": row.get("as_of_date"),
            "is_mortgage": True,
            "current_balance": row.get("current_balance"),
            "native_value": row.get("native_value"),
            "ltv": row.get("ltv"),
            "contractual_payment": row.get("contractual_payment"),
            "current_overpayment": row.get("current_overpayment"),
            "payoff_date": row.get("payoff_date"),
            "current_year_interest": row.get("current_year_interest"),
            "tax_deductible_interest": row.get("tax_deductible_interest"),
            "tax_enabled": tax_enabled,
            "cap_flag": row.get("overpayment_cap_flag"),
            "cap_headroom": row.get("overpayment_cap_headroom"),
            "bank_check": _bank_check_for(csv_dir, prop_inputs.reconcile_ok_abs_eur),
            "links": _page_links(
                out_root, out_dir, csv_dir,
                _workbook_name(out_dir, slug), True, tax_enabled,
            ),
        })

    if rows:
        df = pd.DataFrame(rows)
        df = df.reindex(columns=LOCKED_SUMMARY_COLUMNS)

        raw_rollup_subdir = (port.get("output") or {}).get("csv_subdir", DEFAULT_CSV_SUBDIR)
        # chr(92) is a backslash; stripping it too (alongside a forward slash)
        # tolerates a Windows-style separator in the configured sub-folder.
        rollup_subdir = ("" if raw_rollup_subdir is None else str(raw_rollup_subdir)).strip().strip("/" + chr(92))
        # Portfolio-wide reports live together under portfolio/: the workbooks at
        # its root and the rollup CSVs in its csv/ sub-folder.
        rollup_root = out_root / PORTFOLIO_OUT_DIRNAME
        rollup_csv_dir = (rollup_root / rollup_subdir) if rollup_subdir else rollup_root
        rollup_csv_dir.mkdir(parents=True, exist_ok=True)
        df.to_csv(rollup_csv_dir / "portfolio_summary.csv", index=False)

        totals = build_currency_totals(df)
        totals.to_csv(rollup_csv_dir / "portfolio_totals_by_currency.csv", index=False)

        write_summary_xlsx(df, rollup_root / "portfolio_summary.xlsx", totals=totals)
        _remove_legacy_portfolio_reports(out_root, rollup_subdir, rollup_root)

        page = write_summary_page(out_root, page_entries, totals)
        write_output_guide(out_root, folders)
        print(f"[tools.portfolio] summary page: {page}")

        summary_line = ", ".join(f"{r.currency} ({r.property_count})" for r in totals.itertuples())
        print(f"[tools.portfolio] currency totals: {summary_line}")

    print(f"Wrote portfolio outputs under: {out_root.resolve()}")


if __name__ == "__main__":
    main()
