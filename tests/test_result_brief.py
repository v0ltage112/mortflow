# tests/test_result_brief.py
"""Tests for the plain-English run recap (tools/result_brief.py)."""
from __future__ import annotations

from tools.result_brief import brief_lines


def _write_summary(out, rows):
    """Write a minimal portfolio_summary.csv plus start_here.html in ``out``."""
    folder = out / "portfolio" / "csv"
    folder.mkdir(parents=True)
    header = (
        "as_of_date,property_name,property_kind,currency,"
        "current_balance,native_value,contractual_payment,current_overpayment"
    )
    lines = [header] + [",".join(row) for row in rows]
    (folder / "portfolio_summary.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out / "start_here.html").write_text("<html></html>", encoding="utf-8")


def test_brief_lines_empty_without_outputs(tmp_path):
    """No run outputs yet: the recap prints nothing (a dry run stays quiet)."""
    assert brief_lines(tmp_path) == []


def test_brief_lines_summarises_each_property(tmp_path):
    """One plain line per property: owed/payment or value, with the as-of date."""
    _write_summary(tmp_path, [
        ("2026-12-07", "Property A", "investment", "EUR", "123456.78", "200000.00", "1000.00", "0.0"),
        ("2026-11-30", "Property B", "primary", "EUR", "50000.00", "75000.50", "800.00", "0.0"),
        ("2026-12-25", "Property C", "owned_outright", "PKR", "", "9000000.00", "", ""),
    ])
    lines = brief_lines(tmp_path)
    assert lines[0].startswith("Everything was rebuilt from your latest data")
    assert "files written" in lines[0]
    stripped = [line.strip() for line in lines]
    assert "Property A: owes EUR 123,456.78, payment EUR 1,000.00 (as of 2026-12-07)" in stripped
    assert "Property B: owes EUR 50,000.00, payment EUR 800.00 (as of 2026-11-30)" in stripped
    assert "Property C: worth PKR 9,000,000.00 (as of 2026-12-25)" in stripped


def test_brief_lines_shows_a_standing_extra(tmp_path):
    """A property with a standing extra shows the extra beside the payment."""
    _write_summary(tmp_path, [
        ("2025-12-31", "Old Setup", "investment", "EUR", "1000.00", "1200.00", "500.00", "140.0"),
    ])
    lines = brief_lines(tmp_path)
    assert "payment EUR 500.00 + EUR 140.00 extra" in lines[1]
