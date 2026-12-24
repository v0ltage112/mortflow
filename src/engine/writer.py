# src/engine/writer.py
"""Write the per-property workbook and CSV artefacts.

Finance-readable summary
------------------------
This is the filing cabinet for a mortgage run. It takes the finished Monthly
schedule, Reconcile comparison, daily Events log, the optional Form 11 tax
tables and the pre-built Summary rows, and writes the two deliverables the
business reviews: the ``<slug>_model.xlsx`` workbook and the CSV exports. It
changes no figure; it only lays the tables out, formats money / percent / date
columns, and honours the ``output`` switches (write the workbook, write the
CSVs, include the daily events, which currency symbol, which CSV sub-folder).

Technical summary
-----------------
``write_property_workbook`` and ``write_property_csvs``. Sheet order, table
names, number formats, file names and file contents match the pre-split CLI
exactly; the shapes shared with the valuation-only writer come from ``report``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional, Sequence

import pandas as pd

from .report import (
    add_summary_sheet,
    add_table,
    csv_output_dir,
    format_sheet,
    money_number_format,
    promote_leading_sheets,
    workbook_name_for,
)
from .schema import Inputs

# Money / percent / date column sets per sheet, kept together so a sheet and its
# formatting cannot drift apart.
MONTHLY_MONEY_COLS = [
    "contractual", "overpayment", "lump", "total_paid", "difference",
    "interest_used", "principal_paid",
    "model_eom_balance", "bank_eom_running_balance", "eom_diff_model_minus_bank",
    "property_value",
]
MONTHLY_PCT_COLS = ["annual_rate", "ltv_model_eom", "ltv_bank_eom"]
MONTHLY_DATE_COLS = ["month_start", "payment_date", "posting_date"]
RECONCILE_MONEY_COLS = [
    "amount", "bank_running_balance", "model_amount",
    "model_balance", "diff_model_minus_bank",
]
RECONCILE_DATE_COLS = ["bank_date"]
EVENTS_MONEY_COLS = ["amount", "balance", "property_value"]
EVENTS_PCT_COLS = ["ltv_after_event"]
EVENTS_DATE_COLS = ["date"]
TAX_YEAR_MONEY_COLS = ["interest_posted", "allowable_interest_s97", "principal_paid"]
TAX_YEAR_PCT_COLS = ["avg_occupancy_ratio", "deductible_pct"]
TENANCY_MONEY_COLS = ["rent_amount", "security_deposit"]
TENANCY_DATE_COLS = ["start", "end", "rtb_registration_date"]
TAX_AUDIT_MONEY_COLS = ["interest_used", "principal_paid", "allowable_interest_s97"]
TAX_AUDIT_PCT_COLS = ["occupancy_ratio", "deductible_pct"]
TAX_AUDIT_DATE_COLS = ["month_start", "posting_date"]
VALUATION_VIEW_COLS = ["month_start", "ym", "property_value", "ltv_model_eom", "ltv_bank_eom"]


def write_property_workbook(
    out_dir: Path,
    inputs: Inputs,
    monthly: pd.DataFrame,
    reconcile: pd.DataFrame,
    events: pd.DataFrame,
    summary_rows: Sequence = (),
    summary_money_keys=(),
    summary_pct_keys=(),
    summary_date_keys=(),
    tax_year_df: Optional[pd.DataFrame] = None,
    tenancy_log_df: Optional[pd.DataFrame] = None,
    tax_audit_df: Optional[pd.DataFrame] = None,
) -> None:
    """Write the per-property workbook when the output switches allow it.

    Finance note: the workbook is the review deliverable. It carries the
    Monthly schedule, the Reconcile comparison, the optional daily Events log,
    the optional Form 11 tax sheets, a dedicated Valuation tab (the month-end
    property value and the model and bank LTVs), and the Summary sheet leading
    the workbook. Only presentation happens here; every figure was settled by
    the engine. Nothing is written when ``output.write_excel`` is off.
    """
    out_cfg = inputs.output
    if not out_cfg.write_excel:
        return
    money_fmt = money_number_format(out_cfg.currency)
    workbook_name = workbook_name_for(inputs, out_dir)

    with pd.ExcelWriter(out_dir / workbook_name, engine="openpyxl") as xl:
        monthly.to_excel(xl, sheet_name="Monthly", index=False)
        reconcile.to_excel(xl, sheet_name="Reconcile", index=False)
        # The daily EventsDaily sheet is optional under include_daily_events.
        if out_cfg.include_daily_events:
            events.to_excel(xl, sheet_name="EventsDaily", index=False)

        wb = xl.book
        ws_m = xl.sheets["Monthly"]
        ws_r = xl.sheets["Reconcile"]

        # Tables + formats
        add_table(ws_m, "Monthly")
        add_table(ws_r, "Reconcile")
        format_sheet(
            ws_m,
            money_cols=MONTHLY_MONEY_COLS,
            pct_cols=MONTHLY_PCT_COLS,
            date_cols=MONTHLY_DATE_COLS,
            money_format=money_fmt,
        )
        format_sheet(
            ws_r,
            money_cols=RECONCILE_MONEY_COLS,
            date_cols=RECONCILE_DATE_COLS,
            money_format=money_fmt,
        )

        # EventsDaily is formatted only when it was written.
        if out_cfg.include_daily_events:
            ws_e = xl.sheets["EventsDaily"]
            add_table(ws_e, "EventsDaily")
            format_sheet(
                ws_e,
                money_cols=EVENTS_MONEY_COLS,
                pct_cols=EVENTS_PCT_COLS,
                date_cols=EVENTS_DATE_COLS,
                money_format=money_fmt,
            )

        # ---------------- Tax sheets (optional) ----------------
        if tax_year_df is not None:
            tax_year_df.to_excel(xl, sheet_name="TaxYear", index=False)
            ws_t = xl.sheets["TaxYear"]
            add_table(ws_t, "TaxYear")
            format_sheet(
                ws_t,
                money_cols=TAX_YEAR_MONEY_COLS,
                pct_cols=TAX_YEAR_PCT_COLS,
                date_cols=[],
                money_format=money_fmt,
            )

            tenancy_log_df.to_excel(xl, sheet_name="TenancyLog", index=False)
            ws_log = xl.sheets["TenancyLog"]
            add_table(ws_log, "TenancyLog")
            format_sheet(
                ws_log,
                money_cols=TENANCY_MONEY_COLS,
                pct_cols=[],
                date_cols=TENANCY_DATE_COLS,
                money_format=money_fmt,
            )
        if tax_audit_df is not None:
            tax_audit_df.to_excel(xl, sheet_name="TaxAudit", index=False)
            ws_a = xl.sheets["TaxAudit"]
            add_table(ws_a, "TaxAudit")
            format_sheet(
                ws_a,
                money_cols=TAX_AUDIT_MONEY_COLS,
                pct_cols=TAX_AUDIT_PCT_COLS,
                date_cols=TAX_AUDIT_DATE_COLS,
                money_format=money_fmt,
            )

        # ---------------- Valuation (mortgaged property) ----------------
        # A dedicated value and loan-to-value view, so the property-value path
        # is readable on its own tab instead of being buried among the wide
        # Monthly schedule columns. It reuses figures already in the monthly
        # schedule, so nothing is recomputed. Each column is guarded so a
        # schedule that renames or drops one degrades to a thinner sheet rather
        # than crashing the writer.
        valuation_view = monthly[[c for c in VALUATION_VIEW_COLS if c in monthly.columns]].copy()
        valuation_view.to_excel(xl, sheet_name="Valuation", index=False)
        ws_v = xl.sheets["Valuation"]
        add_table(ws_v, "Valuation")
        format_sheet(
            ws_v,
            money_cols=["property_value"],
            pct_cols=["ltv_model_eom", "ltv_bank_eom"],
            date_cols=["month_start"],
            money_format=money_fmt,
        )

        # ---------------- Summary (values only) ----------------
        add_summary_sheet(
            wb,
            summary_rows,
            money_keys=summary_money_keys,
            pct_keys=summary_pct_keys,
            date_keys=summary_date_keys,
            money_format=money_fmt,
            label_width=48,
            value_width=28,
        )

        # Present Summary first, then the Valuation view, then the detail
        # sheets in their existing creation order.
        promote_leading_sheets(wb, ["Summary", "Valuation"])


def write_property_csvs(
    out_dir: Path,
    inputs: Inputs,
    monthly: pd.DataFrame,
    reconcile: pd.DataFrame,
    events: pd.DataFrame,
    tax_year_df: Optional[pd.DataFrame] = None,
    tax_audit_df: Optional[pd.DataFrame] = None,
) -> None:
    """Write the CSV artefacts when the output switches allow it.

    Finance note: every CSV is written into the configured sub-folder (default
    'csv') so the property folder shows the headline workbook plus a tidy csv/
    folder; an empty sub-folder name restores the flat layout. The daily events
    CSV shares its switch with the workbook sheet so the two stay consistent.
    Nothing is written when ``output.write_csv`` is off.
    """
    out_cfg = inputs.output
    if not out_cfg.write_csv:
        return
    csv_dir = csv_output_dir(out_dir, out_cfg.csv_subdir)
    csv_dir.mkdir(parents=True, exist_ok=True)
    monthly.to_csv(csv_dir / "schedule_monthly.csv", index=False)
    reconcile.to_csv(csv_dir / "reconcile.csv", index=False)
    if out_cfg.include_daily_events:
        events.to_csv(csv_dir / "events_daily.csv", index=False)
    if tax_year_df is not None:
        tax_year_df.to_csv(csv_dir / "tax_year.csv", index=False)
    if tax_audit_df is not None:
        tax_audit_df.to_csv(csv_dir / "tax_audit.csv", index=False)

