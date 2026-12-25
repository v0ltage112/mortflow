# tests/test_doctor.py
"""Tests for the inputs preflight tool (``tools/doctor.py``)."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

from tools.doctor import main

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SAMPLE_DIR = _REPO_ROOT / "data_sample"


@pytest.fixture
def data_dir(tmp_path):
    """A writable copy of the bundled sample data tree."""
    dest = tmp_path / "data"
    shutil.copytree(_SAMPLE_DIR, dest)
    return dest


@pytest.fixture
def out_dir(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    return out


def _run(monkeypatch, capsys, data_dir, out_dir, argv=None):
    """Run doctor against the temp data folder and return (rc, output)."""
    monkeypatch.setenv("MORTGAGE_DATA_DIR", str(data_dir))
    monkeypatch.setenv("MORTGAGE_OUT_DIR", str(out_dir))
    rc = main(argv or [])
    captured = capsys.readouterr()
    return rc, captured.out + captured.err


def _edit_yaml(path: Path, mutate) -> None:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    mutate(raw)
    path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")


def test_sample_data_passes_with_warnings(monkeypatch, capsys, data_dir, out_dir):
    """The bundled sample is usable (exit 0) and the report names its caveats."""
    rc, text = _run(monkeypatch, capsys, data_dir, out_dir)
    assert rc == 0
    assert "Property A" in text and "Property C" in text
    assert "0 error(s)" in text
    # The report points at the tenancy fallback the sample relies on.
    assert "tenancy.sample.yaml" in text
    assert "falling back to tenancy.sample.yaml" in text


def test_missing_actuals_is_an_error(monkeypatch, capsys, data_dir, out_dir):
    """A mortgage property without its actuals file fails the preflight."""
    (data_dir / "property_b" / "actuals.sample.csv").unlink()
    rc, text = _run(monkeypatch, capsys, data_dir, out_dir)
    assert rc == 1
    assert "actuals file not found" in text


def test_missing_lender_profile_is_an_error(monkeypatch, capsys, data_dir, out_dir):
    """A lender key that resolves to no profile fails the preflight."""
    shutil.rmtree(data_dir / "lenders")
    rc, text = _run(monkeypatch, capsys, data_dir, out_dir)
    assert rc == 1
    assert "lender profile 'boi' not found" in text


def test_unknown_and_retired_keys_are_reported(monkeypatch, capsys, data_dir, out_dir):
    """Unknown keys fail the load; the doctor names them and retired keys."""
    inputs = data_dir / "property_a" / "inputs.sample.yaml"

    def mutate(raw):
        raw["mystery_block"] = {"x": 1}
        raw["loan"]["something_new"] = 1
        raw["loan"]["overpayment_cap_pct"] = 0.10

    _edit_yaml(inputs, mutate)
    rc, text = _run(monkeypatch, capsys, data_dir, out_dir)
    assert rc == 1
    assert "mystery_block: unknown top-level block" in text
    assert "loan.something_new: unknown key" in text
    assert "loan.overpayment_cap_pct: retired scalar" in text
    assert "inputs file could not be loaded" in text


def test_todo_markers_are_warned(monkeypatch, capsys, data_dir, out_dir):
    """A template TODO marker is surfaced as a warning, not silently ignored."""
    inputs = data_dir / "property_a" / "inputs.sample.yaml"
    text = inputs.read_text(encoding="utf-8")
    inputs.write_text(
        text.replace(
            "drawdown_amount: 495000",
            "drawdown_amount: 495000  # TODO: placeholder",
        ),
        encoding="utf-8",
    )
    rc, out = _run(monkeypatch, capsys, data_dir, out_dir)
    assert rc == 0
    assert "TODO marker(s)" in out


def test_portfolio_inputs_disagreement_is_warned(monkeypatch, capsys, data_dir, out_dir):
    """A portfolio entry that disagrees with its inputs file is flagged."""
    portfolio = data_dir / "portfolio.yaml"

    def mutate(raw):
        entry = next(p for p in raw["properties"] if p["name"] == "Property B")
        entry["property_kind"] = "investment"
        entry["tax_enabled"] = True

    _edit_yaml(portfolio, mutate)
    rc, text = _run(monkeypatch, capsys, data_dir, out_dir)
    assert rc == 0
    assert "does not match inputs meta.kind" in text
    assert "portfolio tax_enabled=True does not match" in text


def test_valuation_only_needs_anchor(monkeypatch, capsys, data_dir, out_dir):
    """A valuation-only property with no valuation block fails the preflight."""
    inputs = data_dir / "property_c" / "inputs.sample.yaml"
    _edit_yaml(inputs, lambda raw: raw.pop("valuation", None))
    rc, text = _run(monkeypatch, capsys, data_dir, out_dir)
    assert rc == 1
    assert "valuation-only property needs valuation.base_value" in text


def test_missing_portfolio_returns_two(monkeypatch, capsys, data_dir, out_dir):
    """No portfolio.yaml is a setup problem (exit 2), not a data problem."""
    (data_dir / "portfolio.yaml").unlink()
    rc, text = _run(monkeypatch, capsys, data_dir, out_dir)
    assert rc == 2
    assert "no portfolio file" in text
