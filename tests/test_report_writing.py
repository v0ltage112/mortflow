# tests/test_report_writing.py
"""Unit tests for the shared workbook/CSV writer helpers in report.py.

Finance-readable summary
------------------------
Both writers (the mortgage path and the valuation-only path) use the same small
helpers to name the workbook, choose the CSV folder, format named columns, build
the Summary sheet and order the tabs. These tests pin each helper's contract on
in-memory worksheets, so a formatting or naming regression fails here in
milliseconds instead of only showing up as a changed workbook.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from openpyxl import Workbook

from src.engine.report import (
    add_summary_sheet,
    add_table,
    csv_output_dir,
    format_columns,
    promote_leading_sheets,
    workbook_name_for,
)


def test_workbook_name_for_follows_meta_then_folder_then_default(tmp_path):
    """The workbook is <slug>_model.xlsx from the meta name, else the folder, else 'property'."""
    with_name = SimpleNamespace(meta=SimpleNamespace(name="Property A"))
    assert workbook_name_for(with_name, tmp_path) == "property-a_model.xlsx"

    # No meta name: fall back to the output folder's own name.
    no_name = SimpleNamespace(meta=SimpleNamespace(name=""))
    assert workbook_name_for(no_name, Path("my-out")) == "my-out_model.xlsx"
    assert workbook_name_for(SimpleNamespace(meta=None), Path("Some Dir")) == "some-dir_model.xlsx"

    # A folder name that slugifies to nothing falls back to the literal 'property'.
    assert workbook_name_for(no_name, Path("!!!")) == "property_model.xlsx"


def test_csv_output_dir_honours_the_subdir_knob(tmp_path):
    """A sub-folder name nests the CSVs; an empty name keeps them flat."""
    assert csv_output_dir(tmp_path, "csv") == tmp_path / "csv"
    assert csv_output_dir(tmp_path, "exports") == tmp_path / "exports"
    assert csv_output_dir(tmp_path, "") == tmp_path


def test_format_columns_applies_masks_by_name_and_skips_missing():
    """Named columns take their mask; an unknown column is skipped without error."""
    wb = Workbook()
    ws = wb.active
    ws.append(["money", "plain"])
    ws.append([1.5, 2.5])
    ws.append([3.5, 4.5])

    format_columns(ws, [("money", "€#,##0.00"), ("not_on_sheet", "0.00%")])

    assert ws["A2"].number_format == "€#,##0.00"
    assert ws["A3"].number_format == "€#,##0.00"
    # The other column keeps its default format.
    assert ws["B2"].number_format == "General"


def test_add_summary_sheet_formats_rows_and_can_lead_the_workbook():
    """The Summary sheet formats money, percent and date rows and can be promoted first."""
    wb = Workbook()
    detail = wb.active
    detail.title = "Detail"

    ws = add_summary_sheet(
        wb,
        [
            ("Bank running balance (as-of)", 1234.5),
            ("Current annual rate", 0.0365),
            ("As of date (latest bank actual)", "2026-01-31"),
            ("Overpayment cap status (as-of)", "ok"),
        ],
        money_keys={"Bank running balance (as-of)"},
        pct_keys={"Current annual rate"},
        date_keys={"As of date (latest bank actual)"},
        money_format="£#,##0.00",
        label_width=48,
        value_width=28,
    )

    assert ws.title == "Summary"
    assert [ws.cell(row=1, column=c).value for c in (1, 2)] == ["Metric", "Value"]
    assert ws.freeze_panes == "A2"
    assert ws["A1"].font.bold and ws["B1"].font.bold
    assert ws["B2"].number_format == "£#,##0.00"
    assert ws["B3"].number_format == "0.00%"
    assert ws["B4"].number_format == "yyyy-mm-dd"
    # A text row keeps the default format.
    assert ws["B5"].number_format == "General"
    assert ws.column_dimensions["A"].width == 48
    assert ws.column_dimensions["B"].width == 28

    # Summary leads the workbook; the detail tab keeps its place behind it.
    promote_leading_sheets(wb, ["Summary"])
    assert wb.sheetnames == ["Summary", "Detail"]


def test_add_table_skips_empty_sheets_and_names_tables_deterministically():
    """A populated sheet gets one table with a stable name; an empty sheet gets none."""
    def _populated() -> Workbook:
        wb = Workbook()
        ws = wb.active
        ws.title = "Monthly"
        ws.append(["month_start", "total_paid"])
        ws.append(["2026-01-01", 1200.0])
        add_table(ws, "Monthly")
        return wb

    first = _populated()
    second = _populated()
    ws_first = first["Monthly"]
    assert len(ws_first.tables) == 1
    table_name = next(iter(ws_first.tables))
    assert table_name.startswith("Monthly")
    # The name is stable across workbooks: crc32, not the salted built-in hash.
    assert table_name == next(iter(second["Monthly"].tables))

    empty = Workbook()
    empty_ws = empty.active
    add_table(empty_ws, "Empty")
    assert len(empty_ws.tables) == 0
