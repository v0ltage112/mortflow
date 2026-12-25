# tests/test_workbook.py
"""Tests for the Excel input workbook (tools/workbook.py)."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
import yaml
from openpyxl import load_workbook

from src.engine.schema import load_inputs
from tools import workbook
from tools.doctor import check_property


def _write_row(ws, row: int, values: list) -> None:
    """Fill one sheet row the way a user typing into Excel would."""
    for col, value in enumerate(values, start=1):
        ws.cell(row=row, column=col, value=value)


def _filled_workbook(folder: Path) -> Path:
    """Write a template with one complete investment property filled in."""
    path = folder / "mortflow.xlsx"
    workbook.write_template(path)
    wb = load_workbook(path)
    _write_row(wb["Properties"], 2, [
        "Test Flat", "investment", "true", "true", "EUR", "", "", 300000,
        "2024-01-15", 360, 350000, 3.0, 5, "2024-02-05", 3.65, "fixed",
        1370.00, "", 300,
    ])
    _write_row(wb["Actuals"], 2, ["Test Flat", "2024-02-05", "Payment", -1370.00, 298630.00])
    _write_row(wb["Actuals"], 3, ["Test Flat", "2024-02-29", "Interest", 1012.50, 299642.50])
    _write_row(wb["Tenancy"], 2, [
        "Test Flat", "T1", "2024-02-01", "", 1500.0, "monthly", "true", 1, 1500.0,
        "true", "123456", "2024-02-10",
    ])
    wb.save(path)
    return path


def test_template_has_expected_sheets_and_headers(tmp_path):
    """The template carries the instruction sheet, input sheets and example."""
    path = tmp_path / "mortflow.xlsx"
    workbook.write_template(path)
    wb = load_workbook(path)
    assert wb.sheetnames == [
        "Start here", "Properties", "Contracts", "Valuation", "Actuals",
        "Tenancy", "Lender", "Example",
    ]
    props = wb["Properties"]
    headers = [c.value for c in props[1]]
    assert headers[0] == "Name"
    assert "Drawdown date" in headers
    assert props.freeze_panes == "A2"
    assert len(props.data_validations.dataValidation) >= 2


def test_import_workbook_creates_loadable_model_files(tmp_path):
    """A filled workbook compiles into inputs/actuals/portfolio the doctor accepts."""
    xlsx = _filled_workbook(tmp_path)
    data = tmp_path / "data"
    counts = workbook.compile_workbook(xlsx, data)
    assert counts["properties"] == 1
    assert counts["contracts"] == 1
    assert counts["actuals_rows"] == 2
    assert counts["tenancy_rows"] == 1
    assert counts.get("lender_seeded") == 1

    inputs = load_inputs(data / "test-flat" / "inputs.yaml")
    assert inputs.meta.kind == "investment"
    assert inputs.meta.tax_enabled is True
    assert inputs.drawdown_date == date(2024, 1, 15)
    assert inputs.property_price == 350000.0
    assert abs(inputs.contracts[0].rate - 0.0365) < 1e-12
    assert inputs.contracts[0].id == "C1"

    actual_text = (data / "test-flat" / "actuals.csv").read_text(encoding="utf-8")
    assert actual_text.splitlines()[1] == "2024-02-05,Payment,-1370.00,298630.00"

    portfolio_raw = yaml.safe_load((data / "portfolio.yaml").read_text(encoding="utf-8"))
    entry = portfolio_raw["properties"][0]
    assert entry["inputs"] == "test-flat/inputs.yaml"
    assert entry["actuals"] == "test-flat/actuals.csv"
    assert entry["tax_enabled"] is True

    result = check_property(data / "portfolio.yaml", entry)
    assert result.errors == [], result.errors


def test_owned_outright_uses_the_valuation_sheet(tmp_path):
    """An owned-outright row needs a Valuation row and no actuals file."""
    xlsx = tmp_path / "mortflow.xlsx"
    workbook.write_template(xlsx)
    wb = load_workbook(xlsx)
    _write_row(wb["Properties"], 2, [
        "Apt C", "owned_outright", "true", "false", "PKR", "", "", None, None,
        None, None, None, None, None, None, None, None, "", 300,
    ])
    _write_row(wb["Valuation"], 2, ["Apt C", "2020-01-01", 10000000, 3.5, "2026-07-17", 10800000])
    wb.save(xlsx)
    data = tmp_path / "data"
    workbook.compile_workbook(xlsx, data)

    entry = yaml.safe_load((data / "portfolio.yaml").read_text(encoding="utf-8"))["properties"][0]
    assert "actuals" not in entry
    assert not (data / "apt-c" / "actuals.csv").exists()
    inputs = load_inputs(data / "apt-c" / "inputs.yaml")
    assert inputs.meta.kind == "owned_outright"
    assert inputs.meta.mortgage_enabled is False
    result = check_property(data / "portfolio.yaml", entry)
    assert result.errors == [], result.errors


def test_contracts_sheet_overrides_the_single_rate(tmp_path):
    """Contracts rows are used when present, including a standing overpayment."""
    xlsx = _filled_workbook(tmp_path)
    wb = load_workbook(xlsx)
    _write_row(wb["Contracts"], 2, [
        "Test Flat", "C1", "2024-01-15", "2029-01-14", 3.65, "fixed", 1370.00,
        100.0, "2025-01-15", "2029-01-14",
    ])
    _write_row(wb["Contracts"], 3, [
        "Test Flat", "C2", "2029-01-15", "", 4.20, "variable", "", "", "", "",
    ])
    wb.save(xlsx)
    data = tmp_path / "data"
    workbook.compile_workbook(xlsx, data)
    inputs = load_inputs(data / "test-flat" / "inputs.yaml")
    assert [c.id for c in inputs.contracts] == ["C1", "C2"]
    assert inputs.contracts[0].standing_overpayment.amount == 100.0
    assert inputs.contracts[1].end_date is None


def test_missing_required_field_names_the_row_and_property(tmp_path):
    """A blank required cell is a plain error naming row, property and field."""
    xlsx = tmp_path / "mortflow.xlsx"
    workbook.write_template(xlsx)
    wb = load_workbook(xlsx)
    _write_row(wb["Properties"], 2, [
        "No Dates", "primary", "true", "false", "EUR", "", "", 300000, "", 360,
        350000, 3.0, 5, "", 3.65, "fixed", 1370.00, "", 300,
    ])
    wb.save(xlsx)
    with pytest.raises(ValueError) as excinfo:
        workbook.compile_workbook(xlsx, tmp_path / "data")
    message = str(excinfo.value)
    assert "Properties row 2 (No Dates)" in message
    assert "Drawdown date" in message


def test_tax_on_with_no_tenancy_rows_writes_an_empty_tenancy_file(tmp_path):
    """A tax-on property with no Tenancy rows still gets an (empty) tenancy file."""
    xlsx = _filled_workbook(tmp_path)
    wb = load_workbook(xlsx)
    for col in range(1, 13):
        wb["Tenancy"].cell(row=2, column=col).value = None
    wb.save(xlsx)
    data = tmp_path / "data"
    counts = workbook.compile_workbook(xlsx, data)
    assert counts["tenancy_rows"] == 0
    tenancy_file = data / "test-flat" / "tenancy.local.yaml"
    assert tenancy_file.is_file()
    assert "tenancies: []" in tenancy_file.read_text(encoding="utf-8")


def test_unknown_property_reference_is_rejected(tmp_path):
    """A row for a property not listed on Properties is a clear error."""
    xlsx = _filled_workbook(tmp_path)
    wb = load_workbook(xlsx)
    _write_row(wb["Actuals"], 4, ["Ghost Property", "2024-02-05", "Payment", -1.0, None])
    wb.save(xlsx)
    with pytest.raises(ValueError) as excinfo:
        workbook.compile_workbook(xlsx, tmp_path / "data")
    assert "Ghost Property" in str(excinfo.value)


def test_workbook_cli_template_then_empty_import(tmp_path, capsys):
    """The CLI writes the template; an unfilled template is refused in plain words."""
    data = tmp_path / "data"
    data.mkdir()
    assert workbook.main(["template", "--data", str(data)]) == 0
    assert (data / "mortflow.xlsx").is_file()
    rc = workbook.main(["import", "--data", str(data)])
    assert rc == 1
    assert "no rows" in capsys.readouterr().err


def test_mortflow_workbook_command_dispatches(tmp_path):
    """`python -m mortflow workbook template` writes the template."""
    from mortflow.__main__ import main as mortflow_main

    data = tmp_path / "data"
    data.mkdir()
    assert mortflow_main(["workbook", "template", "--data", str(data)]) == 0
    assert (data / "mortflow.xlsx").is_file()


def test_pipeline_auto_compiles_the_workbook(monkeypatch, capsys, tmp_path):
    """`mortflow run` imports mortflow.xlsx before planning when it is present."""
    from tools import pipeline

    data = tmp_path / "data"
    data.mkdir()
    out = tmp_path / "out"
    out.mkdir()
    _filled_workbook(data)
    monkeypatch.setenv("MORTGAGE_DATA_DIR", str(data))
    monkeypatch.setenv("MORTGAGE_OUT_DIR", str(out))
    rc = pipeline.main(["--dry-run"])
    text = capsys.readouterr().out
    assert rc == 0
    assert "[pipeline] imported mortflow.xlsx" in text
    assert (data / "portfolio.yaml").is_file()

