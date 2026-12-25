# tests/test_app.py
"""Tests for the local one-window app (tools/app.py + tools/app_page.html)."""
from __future__ import annotations

import contextlib
import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
import yaml

from tools import app

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _request(url: str, body=None):
    """Return (status, body_bytes, headers) for GET (body None) or JSON POST."""
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read(), dict(response.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers)


def _json(url: str, body=None):
    status, raw, _headers = _request(url, body)
    return status, json.loads(raw.decode("utf-8"))


@pytest.fixture()
def running_app(monkeypatch, tmp_path):
    """Start the app server on a free localhost port against the sample data."""
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setenv("MORTGAGE_DATA_DIR", str(_REPO_ROOT / "data_sample"))
    monkeypatch.setenv("MORTGAGE_OUT_DIR", str(out))
    server, url = app.create_server(0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield url, out
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_page_loads_and_is_self_contained(running_app):
    """The page is one self-contained HTML file with no external requests."""
    url, _out = running_app
    status, raw, headers = _request(url)
    assert status == 200
    assert headers.get("Content-Type", "").startswith("text/html")
    html = raw.decode("utf-8")
    assert "Your mortgages, one window" in html
    assert "Check my files" in html
    assert "Run mortflow" in html
    assert "http://" not in html and "https://" not in html
    assert "<script src=" not in html and "<link" not in html


def test_status_reports_sample_data_and_properties(running_app):
    """GET /api/status shows folders, source and the portfolio property names."""
    url, _out = running_app
    status, info = _json(url + "api/status")
    assert status == 200
    assert info["is_sample"] is True
    assert info["portfolio_exists"] is True
    assert info["results_ready"] is False
    assert "MORTGAGE_DATA_DIR" in info["data_source"]
    assert "Property A" in info["properties"]


def test_status_flags_results_when_summary_exists(running_app):
    """results_ready turns true once start_here.html is in the output folder."""
    url, out = running_app
    (out / "start_here.html").write_text("<h1>Summary</h1>", encoding="utf-8")
    _status, info = _json(url + "api/status")
    assert info["results_ready"] is True


def test_check_returns_property_report(running_app):
    """POST /api/check runs the doctor and returns a JSON report per property."""
    url, _out = running_app
    status, report = _json(url + "api/check", {})
    assert status == 200
    assert report["ok"] is True
    assert report["errors"] == 0
    assert report["properties"], "expected at least one property"
    names = [p["name"] for p in report["properties"]]
    assert "Property A" in names
    for prop in report["properties"]:
        assert prop["state"] in {"ok", "warning", "problem", "disabled"}
        assert isinstance(prop["lines"], list)
        assert isinstance(prop["errors"], list)
        assert isinstance(prop["warnings"], list)


@contextlib.contextmanager
def _server_for(monkeypatch, tmp_path, data_dir):
    """Start a server against an explicit data folder; yield (url, out)."""
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    monkeypatch.setenv("MORTGAGE_DATA_DIR", str(data_dir))
    monkeypatch.setenv("MORTGAGE_OUT_DIR", str(out))
    server, url = app.create_server(0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield url, out
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_check_missing_portfolio_is_reported(monkeypatch, tmp_path):
    """An empty data folder gives missing_portfolio instead of a crash."""
    empty = tmp_path / "empty-data"
    empty.mkdir()
    with _server_for(monkeypatch, tmp_path, empty) as (url, _out):
        _status, report = _json(url + "api/check", {})
        assert report["ok"] is False
        assert report["missing_portfolio"] is True


def test_run_job_streams_log_and_finishes(running_app):
    """POST /api/run starts a background job; /api/run/status reports log + result."""
    url, _out = running_app
    status, started = _json(url + "api/run", {"dry_run": True})
    assert status == 200
    assert started["started"] is True
    deadline = time.time() + 120
    state = {}
    while time.time() < deadline:
        _status, state = _json(url + "api/run/status")
        if not state["running"]:
            break
        time.sleep(0.2)
    assert state["running"] is False
    assert state["ok"] is True
    assert state["returncode"] == 0
    assert "Pipeline plan" in state["log"]


def test_results_serves_pages_and_csv(running_app):
    """GET /results/<path> serves files inside the output folder typed correctly."""
    url, out = running_app
    (out / "start_here.html").write_text("<h1>Summary</h1>", encoding="utf-8")
    (out / "portfolio" / "csv").mkdir(parents=True)
    (out / "portfolio" / "csv" / "portfolio_summary.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    status, raw, headers = _request(url + "results/start_here.html")
    assert status == 200
    assert raw.decode("utf-8") == "<h1>Summary</h1>"
    assert "text/html" in headers.get("Content-Type", "")
    status, raw, headers = _request(url + "results/portfolio/csv/portfolio_summary.csv")
    assert status == 200
    assert "text/csv" in headers.get("Content-Type", "")


def test_results_blocks_path_traversal(running_app, tmp_path):
    """A crafted /results path cannot read files outside the output folder."""
    url, _out = running_app
    secret = tmp_path / "secret.txt"
    secret.write_text("top secret", encoding="utf-8")
    for attempt in ("results/..%2Fsecret.txt", "results/../secret.txt"):
        status, raw, _headers = _request(url + attempt)
        assert status in (403, 404)
        assert b"top secret" not in raw


def test_open_rejects_unknown_target(running_app):
    """POST /api/open only accepts the known targets."""
    url, _out = running_app
    _status, result = _json(url + "api/open", {"target": "nope"})
    assert result["ok"] is False
    assert "unknown target" in result["detail"]


def test_workbook_template_endpoint(monkeypatch, tmp_path):
    """The endpoint writes a real workbook, refuses to clobber without force."""
    data = tmp_path / "data"
    data.mkdir()
    with _server_for(monkeypatch, tmp_path, data) as (url, _out):
        _status, first = _json(url + "api/workbook-template", {})
        assert first["ok"] is True
        target = data / "mortflow.xlsx"
        assert target.is_file()
        from openpyxl import load_workbook

        wb = load_workbook(target, read_only=True)
        assert "Start here" in wb.sheetnames
        wb.close()
        _status, second = _json(url + "api/workbook-template", {})
        assert second["ok"] is False
        assert "already exists" in second["detail"]
        _status, forced = _json(url + "api/workbook-template", {"force": True})
        assert forced["ok"] is True


def test_workbook_template_refuses_sample_folder(running_app):
    """The bundled sample data folder stays clean: template refused there."""
    url, _out = running_app
    _status, result = _json(url + "api/workbook-template", {})
    assert result["ok"] is False
    assert not (_REPO_ROOT / "data_sample" / "mortflow.xlsx").exists()


def test_setup_rejects_folder_without_portfolio(running_app, tmp_path):
    """A data folder without portfolio.yaml fails cleanly and changes nothing."""
    url, _out = running_app
    empty = tmp_path / "no-portfolio"
    empty.mkdir()
    _status, result = _json(url + "api/setup", {"data": str(empty), "out": str(tmp_path / "o")})
    assert result["ok"] is False
    assert result["detail"]


def test_mortflow_help_lists_app(capsys):
    """`python -m mortflow --help` mentions the app command."""
    from mortflow.__main__ import main

    assert main(["--help"]) == 0
    assert "app" in capsys.readouterr().out


def test_stop_when_idle_reports_no_run(running_app):
    """The Stop button gets a clear answer when nothing is running."""
    url, _out = running_app
    _status, state = _json(url + "api/run/status")
    assert state["running"] is False
    _status, result = _json(url + "api/run/stop", {})
    assert result["ok"] is False
    assert "No run is going" in result["detail"]


def test_results_lists_portfolio_and_property_files(monkeypatch, tmp_path):
    """GET /api/results groups outputs: Portfolio first, then properties by name."""
    data = tmp_path / "data"
    data.mkdir()
    (data / "portfolio.yaml").write_text(
        yaml.safe_dump({
            "portfolio_name": "Test",
            "properties": [{
                "name": "Excel Flat",
                "inputs": "excel-flat/inputs.yaml",
                "out_dir": "excel-flat",
                "enabled": True,
            }],
        }),
        encoding="utf-8",
    )
    out = tmp_path / "out"
    (out / "portfolio" / "csv").mkdir(parents=True)
    (out / "runs").mkdir()
    (out / "excel-flat" / "csv").mkdir(parents=True)
    (out / "excel-flat" / "baseline" / "csv").mkdir(parents=True)
    (out / "start_here.html").write_text("<h1>Summary</h1>", encoding="utf-8")
    (out / "README.txt").write_text("guide", encoding="utf-8")
    (out / "portfolio" / "portfolio_summary.xlsx").write_bytes(b"x")
    (out / "portfolio" / "portfolio_baseline_kpis.xlsx").write_bytes(b"x")
    (out / "portfolio" / "csv" / "portfolio_summary.csv").write_text("a\n1\n", encoding="utf-8")
    (out / "portfolio" / "csv" / "portfolio_totals_by_currency.csv").write_text("a\n1\n", encoding="utf-8")
    (out / "excel-flat" / "excel-flat_model.xlsx").write_bytes(b"x")
    (out / "excel-flat" / "csv" / "schedule_monthly.csv").write_text("a\n1\n", encoding="utf-8")
    (out / "excel-flat" / "csv" / "tax_year.csv").write_text("a\n1\n", encoding="utf-8")
    (out / "excel-flat" / "baseline" / "baseline_kpis.xlsx").write_bytes(b"x")
    (out / "excel-flat" / "baseline" / "csv" / "baseline_monthly.csv").write_text("a\n1\n", encoding="utf-8")
    (out / "runs" / "run_1.csv").write_text("ignored", encoding="utf-8")
    with _server_for(monkeypatch, tmp_path, data) as (url, _unused):
        status, result = _json(url + "api/results")
    assert status == 200
    assert result["ready"] is True
    names = [g["name"] for g in result["groups"]]
    assert names == ["Portfolio", "Excel Flat"]
    portfolio = result["groups"][0]["files"]
    labels = [f["label"] for f in portfolio]
    assert "Portfolio summary workbook" in labels
    assert "Totals by property" in labels
    assert all(f["path"].startswith("portfolio/") for f in portfolio)
    flat = result["groups"][1]["files"]
    by_label = {f["label"]: f for f in flat}
    assert by_label["Model workbook (all schedules)"]["path"] == "excel-flat/excel-flat_model.xlsx"
    assert by_label["Monthly schedule (CSV)"]["path"] == "excel-flat/csv/schedule_monthly.csv"
    assert by_label["Baseline KPIs workbook"]["path"] == "excel-flat/baseline/baseline_kpis.xlsx"
    assert by_label["Baseline KPIs workbook"]["kind"] == "workbook"
    assert by_label["Baseline monthly schedule (CSV)"]["path"] == (
        "excel-flat/baseline/csv/baseline_monthly.csv"
    )
    flat_labels = [f["label"] for f in flat]
    # Main outputs first, baseline copies last.
    assert flat_labels.index("Model workbook (all schedules)") < flat_labels.index("Monthly schedule (CSV)")
    assert flat_labels.index("Monthly schedule (CSV)") < flat_labels.index("Baseline KPIs workbook")
    assert all("runs" not in f["path"] for f in flat)
    assert all(Path(f["abs"]).is_absolute() for f in flat)


def test_results_empty_when_no_outputs(running_app):
    """An empty output folder gives ready=false and no groups."""
    url, _out = running_app
    _status, result = _json(url + "api/results")
    assert result["ready"] is False
    assert result["groups"] == []


def test_open_result_blocks_traversal_and_missing(running_app, tmp_path):
    """Opening a result file validates containment and existence first."""
    url, _out = running_app
    (tmp_path / "secret.txt").write_text("top secret", encoding="utf-8")
    _status, blocked = _json(url + "api/open", {"target": "result", "path": "../secret.txt"})
    assert blocked["ok"] is False
    assert "outside the results folder" in blocked["detail"]
    _status, missing = _json(url + "api/open", {"target": "result", "path": "nope.xlsx"})
    assert missing["ok"] is False
    assert "does not exist yet" in missing["detail"]


def test_status_flags_workbook_newer_than_results(monkeypatch, tmp_path):
    """Changing the workbook after a run shows as 'workbook changed' in the app."""
    data = tmp_path / "data"
    data.mkdir()
    workbook_file = data / "mortflow.xlsx"
    workbook_file.write_bytes(b"x")
    with _server_for(monkeypatch, tmp_path, data) as (url, out):
        page = out / "start_here.html"
        page.write_text("<h1>old</h1>", encoding="utf-8")
        os.utime(workbook_file, (1_000_000, 1_000_000))
        os.utime(page, (2_000_000, 2_000_000))
        _status, info = _json(url + "api/status")
        assert info["workbook_newer_than_results"] is False
        os.utime(workbook_file, (3_000_000, 3_000_000))
        _status, info = _json(url + "api/status")
        assert info["workbook_newer_than_results"] is True


def test_window_command_and_browser_override(monkeypatch, tmp_path):
    """The app window uses the browser's --app flag; env override is honoured."""
    command = app._window_command("msedge.exe", "http://127.0.0.1:9/")
    assert command[0] == "msedge.exe"
    assert "--app=http://127.0.0.1:9/" in command
    fake = tmp_path / "browser.exe"
    fake.write_text("", encoding="utf-8")
    monkeypatch.setenv("MORTGAGE_APP_BROWSER", str(fake))
    assert app._find_app_browser() == str(fake)
    monkeypatch.setenv("MORTGAGE_APP_BROWSER", str(tmp_path / "missing.exe"))
    assert app._find_app_browser() is None
    assert app._open_app_window("http://127.0.0.1:9/") is False

