# tests/test_friendly.py
"""Tests for the friendly edges: open results and plain-English failures."""
from __future__ import annotations

import pytest

from mortflow.__main__ import main as mortflow_main
from tools import baseline, open_results, portfolio


def test_find_results_prefers_the_summary_page(tmp_path):
    """find_results returns start_here.html when present, else the folder."""
    assert open_results.find_results(tmp_path) == tmp_path
    page = tmp_path / "start_here.html"
    page.write_text("<html></html>", encoding="utf-8")
    assert open_results.find_results(tmp_path) == page


def test_open_command_opens_the_summary_page(monkeypatch, tmp_path, capsys):
    """`mortflow open` opens the page through the OS opener and reports it."""
    page = tmp_path / "start_here.html"
    page.write_text("<html></html>", encoding="utf-8")
    opened = []
    monkeypatch.setattr(open_results, "_open_path", lambda path: opened.append(path))
    rc = mortflow_main(["open", "--out", str(tmp_path)])
    assert rc == 0
    assert opened == [page]
    assert "opening" in capsys.readouterr().out


def test_open_reports_a_missing_out_folder(monkeypatch, tmp_path, capsys):
    """No output folder yet is a plain message, not a traceback."""
    missing = tmp_path / "does-not-exist"
    rc = open_results.main(["--out", str(missing)])
    assert rc == 1
    assert "does not exist yet" in capsys.readouterr().err


def test_portfolio_stops_with_a_plain_message(tmp_path, capsys):
    """A missing inputs file in a portfolio gives a readable stop, not a traceback."""
    portfolio_path = tmp_path / "portfolio.yaml"
    portfolio_path.write_text(
        "properties:\n  - name: Broken\n    inputs: missing/inputs.yaml\n    enabled: true\n",
        encoding="utf-8",
    )
    with pytest.raises(SystemExit) as excinfo:
        portfolio.main(["--portfolio", str(portfolio_path), "--out", str(tmp_path / "out")])
    assert excinfo.value.code == 1
    err = capsys.readouterr().err
    assert "'Broken' could not run" in err
    assert "python -m mortflow check" in err


def test_baseline_stops_with_a_plain_message(tmp_path, capsys):
    """A missing single-property inputs file is reported in plain words."""
    with pytest.raises(SystemExit) as excinfo:
        baseline.main([
            "--inputs", str(tmp_path / "missing.yaml"),
            "--actuals", str(tmp_path / "missing.csv"),
            "--out", str(tmp_path / "out"),
        ])
    assert excinfo.value.code == 1
    err = capsys.readouterr().err
    assert "could not be built" in err
    assert "python -m mortflow check" in err


def test_mortflow_run_catches_a_config_error_with_hints(monkeypatch, tmp_path, capsys):
    """A config ValueError at the CLI edge prints a sentence + the check hint."""
    bad = tmp_path / "portfolio.yaml"
    bad.write_text("portfolio_name: no properties here\n", encoding="utf-8")
    monkeypatch.setenv("MORTGAGE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MORTGAGE_OUT_DIR", str(tmp_path / "out"))
    rc = mortflow_main(["run", "--portfolio", str(bad), "--out", str(tmp_path / "out")])
    assert rc == 1
    err = capsys.readouterr().err
    assert "run could not finish" in err
    assert "python -m mortflow check" in err
    assert "Traceback" not in err
