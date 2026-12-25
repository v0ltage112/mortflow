# tests/test_mortflow_cli.py
"""Tests for the unified ``python -m mortflow`` command."""
from __future__ import annotations

from pathlib import Path

import pytest

from mortflow.__main__ import main

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _sample_env(monkeypatch, tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setenv("MORTGAGE_DATA_DIR", str(_REPO_ROOT / "data_sample"))
    monkeypatch.setenv("MORTGAGE_OUT_DIR", str(out))
    return out


def test_help_lists_the_commands(capsys):
    """--help lists every subcommand and a usage line."""
    assert main(["--help"]) == 0
    out = capsys.readouterr().out
    for name in ("setup", "check", "new-property", "baseline", "run", "audit"):
        assert name in out


def test_no_arguments_prints_help(capsys):
    """Running with no arguments prints help and exits cleanly."""
    assert main([]) == 0
    assert "usage: python -m mortflow" in capsys.readouterr().out


def test_unknown_command_returns_two(capsys):
    """An unknown subcommand prints an error and exits 2."""
    assert main(["frobnicate"]) == 2
    assert "unknown command" in capsys.readouterr().err


def test_check_dispatches_to_doctor(monkeypatch, capsys, tmp_path):
    """`mortflow check` runs the doctor against the configured data folder."""
    _sample_env(monkeypatch, tmp_path)
    assert main(["check"]) == 0
    out = capsys.readouterr().out
    assert "[doctor]" in out
    assert "Property A" in out


def test_run_dry_run_dispatches_to_pipeline(monkeypatch, capsys, tmp_path):
    """`mortflow run --dry-run` prints the pipeline plan without running it."""
    _sample_env(monkeypatch, tmp_path)
    assert main(["run", "--dry-run"]) == 0
    assert "Pipeline plan" in capsys.readouterr().out


def test_new_property_dispatches(tmp_path):
    """`mortflow new-property` scaffolds a property folder."""
    data = tmp_path / "data"
    data.mkdir()
    rc = main(
        ["new-property", "--data", str(data), "--name", "CLI Flat", "--kind", "primary"]
    )
    assert rc == 0
    assert (data / "cli-flat" / "inputs.yaml").is_file()


def test_baseline_help_exits_zero(capsys):
    """Subcommand options are forwarded to the underlying tool."""
    with pytest.raises(SystemExit) as excinfo:
        main(["baseline", "--help"])
    assert excinfo.value.code == 0
    assert "--portfolio" in capsys.readouterr().out


def test_portfolio_defaults_to_configured_data_folder(monkeypatch, capsys, tmp_path):
    """tools.portfolio --portfolio is optional: it defaults from the config."""
    from tools import portfolio

    _sample_env(monkeypatch, tmp_path)
    # --only with a non-existent name selects nothing, so no engine runs; the
    # point is that parsing succeeds without --portfolio.
    portfolio.main(["--only", "No Such Property"])
    assert "Wrote portfolio outputs under" in capsys.readouterr().out
