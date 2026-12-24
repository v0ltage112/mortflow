# src/engine/report.py
"""Excel formatting and portal-style summary metrics.

Finance-readable summary
------------------------
This module is the presentation and headline-number layer. It does not run the
loan simulation; it takes the already-computed schedule and event log and (a)
makes the Excel workbook readable (tables, currency/percent/date formats) and
(b) computes the \"portal-style\" figures a lender's online portal would show on
a chosen date, namely the principal excluding interest not yet posted and the
year-to-date interest including accrual up to that date. These feed the Summary
sheet that a reviewer reads first.

Technical summary
-----------------
Worksheet helpers ``_add_table`` and ``_format_sheet`` plus the
``compute_portal_style_metrics`` calculation. The metric reuses
``rate_lookup_for`` from ``.simulate`` to re-accrue interest day by day.

Phase 5 / S1 note: lifted verbatim out of the original ``src/engine.py`` \"XLSX
helpers\" and \"Portal-style Summary metrics\" sections. Behaviour is unchanged;
only the module header, per-function finance notes, and the stderr status line
were added.

Phase 6 / S4 note: currency formatting is now data-driven. ``money_number_format``
maps an ISO currency code to the Excel money mask, and ``_format_sheet`` takes an
optional ``money_format`` argument. Both default to the original euro mask
(``€#,##0.00``), so every pre-S4 caller and the locked outputs are unchanged; the
CLI and the valuation-only path pass the currency-derived mask so the ``output``
block's ``currency`` knob is honoured in one place.

Phase 10 / S2 note: the portal metric's interest re-accrual is repointed onto
the contracts model. It now calls ``rate_lookup_for(inputs)`` (contracts, with a
rate_blocks fallback) instead of ``build_rate_lookup(inputs.rate_blocks)``.
Contracts reproduce the same per-month rate, so the portal principal and
year-to-date interest are byte-identical. ``day_count`` stays sourced from
``inputs.day_count``; sourcing it from the lender profile is deferred to a later
session so the golden accrual divisor does not move here.
"""

from __future__ import annotations

import zlib
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, Optional

import pandas as pd
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

from .helpers import day_count_divisor, month_index, slugify
from .schema import Inputs
from .monthly import rate_lookup_for


# Phase 6 / S4: map an ISO currency code to the symbol shown in front of money
# values in the workbook. EUR maps to the exact euro mask the engine used before
# these knobs were honoured, so the default keeps locked outputs unchanged.
CURRENCY_SYMBOLS: Dict[str, str] = {
    "EUR": "€",
    "GBP": "£",
    "USD": "$",
}

# The euro mask the engine used before S4. Kept as the default everywhere so an
# unchanged config formats money exactly as it did before.
DEFAULT_MONEY_FORMAT = "€#,##0.00"


def money_number_format(currency: Optional[str]) -> str:
    """Return the Excel number format for a currency code.

    Finance note: picks the symbol the workbook shows in front of money values.
    A known code (EUR, GBP, USD) uses its symbol; anything else falls back to the
    ISO code as a prefix so the figure is still labelled. EUR reproduces the exact
    euro mask used before the currency knob existed, so the default never moves a
    locked output.
    """
    # Normalise so 'eur', ' EUR ', and None all resolve sensibly.
    code = (currency or "EUR").strip().upper()
    symbol = CURRENCY_SYMBOLS.get(code)
    if symbol is not None:
        # Known symbol sits directly in front of the number, matching the
        # original euro format string character for character for EUR.
        return f"{symbol}#,##0.00"
    # Unknown code: prefix the ISO code and a space so the value stays labelled.
    return f'\"{code} \"#,##0.00'


# =====================================================================
# XLSX helpers (tables + number formats)
# =====================================================================

def add_table(ws, name_hint="Tbl"):
    """Convert an entire worksheet into an Excel table if it has data.

    Finance note: turning each sheet into a proper Excel table is purely
    cosmetic for the reviewer (filters, striping); it does not change any
    reported figure.
    """
    max_row, max_col = ws.max_row, ws.max_column
    if max_row < 2 or max_col < 1:
        return
    ref = f"A1:{get_column_letter(max_col)}{max_row}"
    safe = "".join(ch for ch in name_hint if ch.isalnum())[:20]
    # Deterministic suffix: Python's built-in hash() is salted per process, so
    # using it here made the workbook table names (and therefore the .xlsx
    # bytes) differ between runs. crc32 is stable across processes, so the same
    # inputs now produce a byte-identical workbook, matching the product's
    # determinism guarantee.
    suffix = zlib.crc32(f"{ws.title}|{ref}".encode("utf-8")) % 10000
    tbl = Table(displayName=f"{safe}{suffix}", ref=ref)
    style = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True)
    tbl.tableStyleInfo = style
    ws.add_table(tbl)


def format_columns(ws, specs) -> None:
    """Apply (column name, Excel number format) pairs to a sheet's data cells.

    Finance note: this is the single place that decides how a named column's
    numbers look (money, percent, date or plain number). A column that is not
    on the sheet is skipped, so a thinner sheet never breaks the formatting.

    Technical note: the header row is mapped to column indexes once, then each
    named column's data cells (row 2 down) take the requested mask. Shared by
    the engine workbook writer and the portfolio rollup formatter.
    """
    headers = {ws.cell(row=1, column=c).value: c for c in range(1, ws.max_column + 1)}
    for col_name, numfmt in specs:
        col = headers.get(col_name)
        if not col:
            continue
        for r in range(2, ws.max_row + 1):
            ws.cell(row=r, column=col).number_format = numfmt


def format_sheet(ws, money_cols=None, pct_cols=None, date_cols=None, freeze=True, money_format=DEFAULT_MONEY_FORMAT):
    """Apply consistent formatting to a worksheet in-place.

    Finance note: this only controls how numbers look (money, percent, dates) and
    column widths in the workbook. The underlying values are untouched, so it has
    no effect on the model's results. ``money_format`` defaults to the euro mask
    used before S4; the CLI passes a currency-derived mask so the ``output``
    block's ``currency`` knob is honoured without changing any figure.
    """
    money_cols = set(money_cols or [])
    pct_cols = set(pct_cols or [])
    date_cols = set(date_cols or [])

    # Header
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(vertical="center")
    if freeze:
        ws.freeze_panes = "A2"

    # Money columns use the caller's mask (euro by default, so unchanged runs
    # look identical); percent and date masks are fixed presentation choices.
    specs = (
        [(col, money_format) for col in money_cols]
        + [(col, "0.00%") for col in pct_cols]
        + [(col, "yyyy-mm-dd") for col in date_cols]
    )
    format_columns(ws, specs)

    # Simple width heuristic
    for c in range(1, ws.max_column + 1):
        header = ws.cell(row=1, column=c).value or ""
        ws.column_dimensions[get_column_letter(c)].width = min(max(10, len(str(header)) + 2), 28)


# Earlier code and docs called these helpers with a leading underscore; the
# aliases keep those call sites working.
_add_table = add_table
_format_sheet = format_sheet


# =====================================================================
# Shared workbook / CSV writer helpers
# =====================================================================
# The mortgage CLI and the valuation-only path both write a <slug>_model.xlsx
# workbook at the property root, CSVs under the configured sub-folder (default
# "csv"), and a headline Summary sheet built from (label, value) pairs that
# leads the workbook. These helpers hold that shared shape once, so the two
# writers cannot drift apart.

def workbook_name_for(inputs: Inputs, out_dir: Path) -> str:
    """Return the per-property workbook file name, ``<slug>_model.xlsx``.

    Finance note: each property gets its own clearly named workbook, derived
    from the same slug its output folder uses (for example 'Property A' ->
    'property-a_model.xlsx'), rather than one generic file name. A config with
    no property name falls back to the output folder's name, then to
    'property'.
    """
    meta_name = inputs.meta.name if (inputs.meta and inputs.meta.name) else None
    slug = slugify(meta_name) if meta_name else (slugify(out_dir.name) or "property")
    return f"{slug}_model.xlsx"


def csv_output_dir(out_dir: Path, csv_subdir: str) -> Path:
    """Return the folder the CSV artefacts go in.

    Finance note: every CSV sits under the configured sub-folder (default
    'csv') so a property folder shows the headline workbook plus a tidy csv/
    folder. An empty sub-folder name restores the flat layout with the CSVs
    beside the workbook. The caller creates the folder.
    """
    return (out_dir / csv_subdir) if csv_subdir else out_dir


def promote_leading_sheets(wb, lead) -> None:
    """Move the named sheets to the front, keeping every other sheet in place.

    Finance note: purely cosmetic tab order - the Summary and Valuation views
    lead the workbook so a reviewer sees the headline figures first. No value
    or formula is touched.
    """
    wb._sheets = [wb[t] for t in lead if t in wb.sheetnames] + [
        ws for ws in wb._sheets if ws.title not in lead
    ]


def add_summary_sheet(
    wb,
    rows,
    *,
    money_keys=(),
    pct_keys=(),
    date_keys=(),
    money_format: str = DEFAULT_MONEY_FORMAT,
    label_width: int = 28,
    value_width: int = 28,
):
    """Add the headline Metric/Value worksheet built from (label, value) rows.

    Finance note: the Summary sheet is the one-look page a reviewer reads first.
    This writes the label/value rows and formats the cells the caller names as
    money, percent or date, so the sheet reads consistently whichever path
    produced it. Formatting only; no figure is changed here.
    """
    ws = wb.create_sheet("Summary")
    ws.append(["Metric", "Value"])
    for label, value in rows:
        ws.append([label, value])
    ws.freeze_panes = "A2"
    ws["A1"].font = Font(bold=True)
    ws["B1"].font = Font(bold=True)
    for r in range(2, ws.max_row + 1):
        key = ws.cell(row=r, column=1).value
        cell = ws.cell(row=r, column=2)
        if key in money_keys:
            cell.number_format = money_format
        if key in pct_keys:
            cell.number_format = "0.00%"
        if key in date_keys:
            cell.number_format = "yyyy-mm-dd"
    ws.column_dimensions["A"].width = label_width
    ws.column_dimensions["B"].width = value_width
    return ws


# =====================================================================
# Portal-style Summary metrics
# =====================================================================

def compute_portal_style_metrics(
    snapshot_date: Optional[date], inputs: Inputs, events_df: pd.DataFrame, monthly: pd.DataFrame
) -> Dict[str, float]:
    """Compute high-level portal-style metrics for summary reporting.

    Finance note: this reproduces what a borrower would see on the bank's portal
    on ``snapshot_date``: the outstanding principal excluding interest that has
    not yet been posted, and the year-to-date interest (already-posted interest
    plus accrual up to the day before the snapshot). It is the headline figure
    pair on the Summary sheet.

    ``principal_excl_unposted``
        Balance after the last posted event on or before ``snapshot_date``.

    ``ytd_interest_portal``
        Sum of posted interest in the calendar year plus the accrual for the
        current month up to (but excluding) ``snapshot_date``.  This mirrors how
        many lender portals display \"accrued but not yet posted\" interest.
    """
    if snapshot_date is None or events_df.empty:
        return {"principal_excl_unposted": None, "ytd_interest_portal": None}

    upto = events_df.loc[events_df["date"] <= snapshot_date].sort_values("date")
    last_bal = float(upto.iloc[-1]["balance"]) if not upto.empty else float(inputs.principal_at_drawdown)

    md = monthly.copy()
    md["posting_date"] = pd.to_datetime(md["posting_date"])
    snap_ts = pd.Timestamp(snapshot_date)

    posted_mask = (md["posting_date"].dt.year == snap_ts.year) & (md["posting_date"] <= snap_ts)
    posted_ytd = float(md.loc[posted_mask, "interest_used"].sum())

    # Accrual from day AFTER last posted interest to (snapshot_date - 1)
    last_post = (
        upto.loc[upto["kind"] == "Interest", "date"].max()
        if not upto.loc[upto["kind"] == "Interest"].empty
        else None
    )
    start = (last_post + timedelta(days=1)) if pd.notna(last_post) else inputs.drawdown_date
    end = snapshot_date - timedelta(days=1)

    accr = 0.0
    if start <= end:
        debits = (
            events_df.loc[
                (events_df["date"] >= start)
                & (events_df["date"] <= end)
                & (events_df["kind"].isin(["Payment", "Extra", "Lump"]))
            ]
            .groupby("date")["amount"]
            .sum()
            .to_dict()
        )
        before = events_df.loc[events_df["date"] < start].sort_values("date")
        bal = float(before.iloc[-1]["balance"]) if not before.empty else float(inputs.principal_at_drawdown)

        divisor = day_count_divisor(inputs.day_count)
        rate_of = rate_lookup_for(inputs)
        cur = start
        while cur <= end:
            mnum = month_index(inputs.drawdown_date, cur)
            annual = rate_of(mnum)
            daily_rate = annual / divisor
            accr += bal * daily_rate
            if cur in debits:
                bal -= float(debits[cur])
            cur += timedelta(days=1)

    ytd_portal = posted_ytd + round(accr, 2)
    return {"principal_excl_unposted": last_bal, "ytd_interest_portal": ytd_portal}