# tests/test_summary_page.py
"""Tests for the plain-English results page (tools/summary_page.py)."""
from __future__ import annotations

from datetime import date

from tools.summary_page import (
    GUIDE_FILENAME,
    PAGE_FILENAME,
    render_output_guide,
    render_summary_page,
    write_output_guide,
    write_summary_page,
)


def _mortgage_entry(**overrides):
    entry = {
        "name": "Property A",
        "kind": "investment",
        "currency": "EUR",
        "as_of": date(2026, 6, 15),
        "is_mortgage": True,
        "current_balance": 483068.61,
        "native_value": 587822.82,
        "ltv": 0.8218,
        "contractual_payment": 2123.44,
        "current_overpayment": 200.0,
        "payoff_date": date(2055, 4, 5),
        "current_year_interest": 7338.97,
        "tax_deductible_interest": 7338.97,
        "tax_enabled": True,
        "cap_flag": "approaching",
        "cap_headroom": 12.34,
        "bank_check": {"status": "ok", "worst": 10.54, "tolerance": 300.0},
        "links": [
            {"label": "Open the Excel workbook", "href": "property-a/property-a_model.xlsx"},
            {"label": "Monthly table (CSV)", "href": "property-a/csv/schedule_monthly.csv"},
        ],
    }
    entry.update(overrides)
    return entry


def _totals():
    return [
        {
            "currency": "EUR",
            "property_count": 2,
            "total_native_value": 1063822.82,
            "total_current_balance": 483068.61,
            "total_overpaid_to_date": 2400.0,
        }
    ]


def test_page_shows_plain_english_figures_and_links():
    """Everyday labels, formatted money and the file links all appear."""
    html = render_summary_page([_mortgage_entry()], _totals())
    assert "Your properties at a glance" in html
    assert "As of 2026-06-15" in html
    assert "What you still owe" in html
    assert "€483,068.61" in html
    assert "€587,822.82" in html
    assert "82.2%" in html
    assert "includes €200.00 extra" in html
    assert "2055-04-05" in html
    assert "Bank records match the model" in html
    assert "€10.54" in html
    assert "Close to the overpayment limit this month" in html
    assert "€12.34" in html
    assert 'href="property-a/property-a_model.xlsx"' in html
    assert "Open the Excel workbook" in html
    assert "What the numbers mean" in html
    assert "not financial advice" in html


def test_page_is_offline_and_self_contained():
    """One file, no scripts, no external requests, responsive viewport."""
    html = render_summary_page([_mortgage_entry()], _totals())
    assert "http://" not in html and "https://" not in html
    assert "<script" not in html
    assert "<link" not in html
    assert 'name="viewport"' in html
    assert "prefers-color-scheme: dark" in html


def test_owned_outright_and_breached_cap_and_bank_warning():
    """Valuation-only card, cap breach wording and a bank warning all render."""
    owned = {
        "name": "Apt C",
        "kind": "owned_outright",
        "currency": "PKR",
        "as_of": date(2026, 7, 17),
        "is_mortgage": False,
        "native_value": 10000000,
        "tax_enabled": False,
        "links": [],
    }
    breached = _mortgage_entry(
        name="Flat B",
        cap_flag="breached",
        cap_headroom=-37.66,
        bank_check={"status": "check", "worst": 450.0, "tolerance": 300.0},
    )
    html = render_summary_page([owned, breached], _totals())
    assert "Owned outright" in html
    assert "PKR 10,000,000.00" in html
    assert "None, owned outright" in html
    assert "Over the overpayment limit this month" in html
    assert "€37.66" in html
    assert "Worth a look" in html
    assert "€450.00" in html


def test_values_are_escaped():
    """A hostile property name cannot inject markup into the page."""
    html = render_summary_page(
        [_mortgage_entry(name='<script>alert("x")</script>')], _totals()
    )
    assert "<script>alert" not in html
    assert "&lt;script&gt;" in html


def test_empty_portfolio_says_so():
    """No enabled properties still produces a readable page."""
    html = render_summary_page([], [])
    assert "No enabled properties were run." in html


def test_write_summary_page_writes_start_here(tmp_path):
    """write_summary_page creates start_here.html and returns its path."""
    page = write_summary_page(tmp_path, [_mortgage_entry()], _totals())
    assert page == tmp_path / PAGE_FILENAME
    assert page.is_file()
    assert "Your properties at a glance" in page.read_text(encoding="utf-8")


def test_output_guide_lists_each_folder(tmp_path):
    """README.txt maps the output folder in plain English and names each folder."""
    text = render_output_guide(["property-a", "excel-flat"])
    assert "start_here.html" in text
    assert "portfolio/" in text
    assert "property-a/" in text and "excel-flat/" in text
    assert "runs/" in text
    assert "baseline/" in text
    guide = write_output_guide(tmp_path, ["property-a"])
    assert guide == tmp_path / GUIDE_FILENAME
    assert guide.is_file()
    assert "property-a/" in guide.read_text(encoding="utf-8")
