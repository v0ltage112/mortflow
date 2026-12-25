# tests/test_new_property.py
"""Tests for the property scaffolder (tools/new_property.py)."""
from __future__ import annotations

from pathlib import Path

import yaml

from src.engine.schema import load_inputs
from tools import new_property
from tools.doctor import main as doctor_main

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SAMPLE_DATA = _REPO_ROOT / "data_sample"


def _data_dir(tmp_path: Path) -> Path:
    data = tmp_path / "data"
    data.mkdir()
    return data


def test_scaffold_investment_creates_files_and_portfolio_entry(tmp_path, capsys):
    """A new investment property gets inputs, actuals, tenancy, lender and entry."""
    data = _data_dir(tmp_path)
    rc = new_property.main(
        ["--data", str(data), "--name", "Test Flat", "--kind", "investment"]
    )
    assert rc == 0
    prop = data / "test-flat"
    assert (prop / "inputs.yaml").is_file()
    assert (prop / "actuals.csv").is_file()
    assert (prop / "tenancy.local.yaml").is_file()
    # The sample lender rulebook is seeded so the scaffold is loadable.
    assert (data / "lenders" / "sample_lender.yaml").is_file()

    inputs = load_inputs(prop / "inputs.yaml")
    assert inputs.meta is not None
    assert inputs.meta.kind == "investment"
    assert inputs.meta.tax_enabled is True
    assert inputs.contracts, "starter inputs should carry one contract"

    raw = yaml.safe_load((data / "portfolio.yaml").read_text(encoding="utf-8"))
    entry = next(p for p in raw["properties"] if p["name"] == "Test Flat")
    assert entry["inputs"] == "test-flat/inputs.yaml"
    assert entry["actuals"] == "test-flat/actuals.csv"
    assert entry["property_kind"] == "investment"
    assert entry["tax_enabled"] is True
    assert entry["enabled"] is True
    out = capsys.readouterr().out
    assert "created " in out and "TODO" in out


def test_scaffold_primary_has_no_tenancy_file(tmp_path):
    """A primary residence gets actuals but no tenancy file and tax off."""
    data = _data_dir(tmp_path)
    assert new_property.main(
        ["--data", str(data), "--name", "Home", "--kind", "primary"]
    ) == 0
    prop = data / "home"
    assert (prop / "inputs.yaml").is_file()
    assert (prop / "actuals.csv").is_file()
    assert not (prop / "tenancy.local.yaml").exists()
    assert load_inputs(prop / "inputs.yaml").meta.tax_enabled is False


def test_scaffold_owned_outright_requires_no_actuals(tmp_path):
    """An owned-outright property gets valuation inputs only, no actuals or lender."""
    data = _data_dir(tmp_path)
    assert new_property.main(
        ["--data", str(data), "--name", "Apt", "--kind", "owned_outright"]
    ) == 0
    prop = data / "apt"
    assert (prop / "inputs.yaml").is_file()
    assert not (prop / "actuals.csv").exists()
    assert not (data / "lenders").exists()
    raw = yaml.safe_load((data / "portfolio.yaml").read_text(encoding="utf-8"))
    entry = next(p for p in raw["properties"] if p["name"] == "Apt")
    assert "actuals" not in entry
    assert entry["property_kind"] == "owned_outright"


def test_scaffold_refuses_the_bundled_sample_folder(capsys):
    """Writing into the committed sample data folder is refused."""
    before = sorted(p.name for p in _SAMPLE_DATA.iterdir())
    rc = new_property.main(
        ["--data", str(_SAMPLE_DATA), "--name", "Nope", "--kind", "primary"]
    )
    assert rc == 2
    assert "data_sample" in capsys.readouterr().err
    assert sorted(p.name for p in _SAMPLE_DATA.iterdir()) == before


def test_scaffold_refuses_to_overwrite_without_force(tmp_path, capsys):
    """A second run refuses; --force rewrites files without duplicating the entry."""
    data = _data_dir(tmp_path)
    args = ["--data", str(data), "--name", "Flat", "--kind", "investment"]
    assert new_property.main(args) == 0
    assert new_property.main(args) == 1
    assert "already" in capsys.readouterr().err
    assert new_property.main(args + ["--force"]) == 0
    raw = yaml.safe_load((data / "portfolio.yaml").read_text(encoding="utf-8"))
    assert [p["name"] for p in raw["properties"]].count("Flat") == 1


def test_scaffold_rejects_unknown_kind(tmp_path, capsys):
    """An unknown kind is a usage error and writes nothing."""
    data = _data_dir(tmp_path)
    assert new_property.main(
        ["--data", str(data), "--name", "X", "--kind", "castle"]
    ) == 2
    assert "unknown kind" in capsys.readouterr().err


def test_scaffold_appends_to_existing_portfolio(tmp_path):
    """An existing portfolio.yaml keeps its comments and gains the new entry."""
    data = _data_dir(tmp_path)
    (data / "portfolio.yaml").write_text(
        "# keep this comment\nportfolio_name: Mine\nproperties:\n"
        "  - name: Existing\n    inputs: existing/inputs.yaml\n    enabled: false\n",
        encoding="utf-8",
    )
    assert new_property.main(
        ["--data", str(data), "--name", "Second", "--kind", "owned_outright"]
    ) == 0
    text = (data / "portfolio.yaml").read_text(encoding="utf-8")
    assert "# keep this comment" in text
    raw = yaml.safe_load(text)
    assert [p["name"] for p in raw["properties"]] == ["Existing", "Second"]


def test_scaffolded_property_passes_doctor_once_actuals_filled(
    tmp_path, monkeypatch, capsys
):
    """The generated investment scaffold is valid once one actuals row exists."""
    data = _data_dir(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    assert new_property.main(
        ["--data", str(data), "--name", "Test Flat", "--kind", "investment"]
    ) == 0
    capsys.readouterr()
    (data / "test-flat" / "actuals.csv").write_text(
        "date,type,amount,run_balance\n2026-01-05,Payment,-1346.00,298654.00\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("MORTGAGE_DATA_DIR", str(data))
    monkeypatch.setenv("MORTGAGE_OUT_DIR", str(out))
    rc = doctor_main([])
    output = capsys.readouterr().out
    assert rc == 0, output
    assert "TODO marker(s)" in output
