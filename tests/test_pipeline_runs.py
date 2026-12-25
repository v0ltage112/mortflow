# tests/test_pipeline_runs.py
"""Tests for the run spine: run id, manifest, run index, ordering and the pipeline.

These tests cover `src/runlog.py` (run identity, hashing, the manifest and the
append-only run index), the optional `sequence:` ordering in `tools/portfolio.py`
and `tools/pipeline.py` itself: the dry-run plan (writes nothing), the recorded
stage sequence, the `sequence:` key reordering the plan, and the failure path
(a failed stage is recorded and the run stops).

The end-to-end tests run the real pipeline against the bundled sample data with
outputs in a throwaway folder, so a developer's own data and outputs are never
touched. They also check that the pipeline writes the same output files as the
two tools it drives, plus the run record under `runs/`.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List

import pytest
import pandas as pd
import yaml

from src import runlog
from tools import pipeline, portfolio

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE = REPO_ROOT / "data_sample"

RUN_ID_PATTERN = re.compile(r"^\d{8}T\d{6}Z-[0-9a-f]{6}$")


def _write_portfolio(path: Path, entries: List[Dict]) -> Path:
    """Write a throwaway portfolio.yaml with the given entries."""
    data = {"portfolio_name": "Test portfolio", "properties": entries}
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def _sample_entry(name: str = "Property A", **overrides) -> Dict:
    """Return a portfolio entry pointing at one bundled sample property.

    Paths are absolute so the throwaway portfolio can live in a temp folder and
    still resolve the bundled sample data.
    """
    folder = SAMPLE / name.lower().replace(" ", "_")
    entry: Dict = {
        "name": name,
        "property_kind": "investment",
        "inputs": str((folder / "inputs.sample.yaml").resolve()),
        "actuals": str((folder / "actuals.sample.csv").resolve()),
        "enabled": True,
        "out_dir": name.lower().replace(" ", "-"),
        "tax_enabled": False,
    }
    entry.update(overrides)
    if entry.get("actuals") is None:
        entry.pop("actuals", None)
    return entry


# --------------------------------------------------------------------- runlog


def test_new_run_id_is_sortable_and_unique():
    """A run id is a UTC timestamp plus six hex characters, and sorts by time."""
    first = runlog.new_run_id()
    second = runlog.new_run_id()
    assert RUN_ID_PATTERN.match(first), first
    assert RUN_ID_PATTERN.match(second), second
    assert first != second

    # Explicit timestamps give a deterministic, chronologically sorted pair.
    early = runlog.new_run_id(now=datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc))
    late = runlog.new_run_id(now=datetime(2026, 1, 2, 3, 4, 6, tzinfo=timezone.utc))
    assert early.startswith("20260102T030405Z-")
    assert late.startswith("20260102T030406Z-")
    assert early < late


def test_sha256_file_and_file_record(tmp_path):
    """Fingerprints match hashlib, a missing file reads as None, paths are relative inside the root."""
    root = tmp_path / "out"
    (root / "property-a").mkdir(parents=True)
    target = root / "property-a" / "data.csv"
    target.write_bytes(b"a,b\n1,2\n")
    outside = tmp_path / "inputs.yaml"
    outside.write_text("x: 1\n", encoding="utf-8")

    assert runlog.sha256_file(target) == hashlib.sha256(b"a,b\n1,2\n").hexdigest()
    assert runlog.sha256_file(tmp_path / "missing.csv") is None

    inside_record = runlog.file_record(target, root)
    assert inside_record["path"] == "property-a/data.csv"
    assert inside_record["bytes"] == 8
    assert inside_record["sha256"] == runlog.sha256_file(target)

    # A file outside the output root is recorded with its absolute path.
    outside_record = runlog.file_record(outside, root)
    assert Path(outside_record["path"]).is_absolute()

    # file_records skips files that do not exist.
    records = runlog.file_records([target, tmp_path / "missing.csv"], root)
    assert [r["path"] for r in records] == ["property-a/data.csv"]


def test_recorder_writes_manifest_and_index(tmp_path):
    """A finished run leaves a manifest with ordered steps and one index line."""
    out_root = tmp_path / "out"

    with runlog.RunRecorder(out_root, name="pipeline", args={"stage": "all"}) as recorder:
        run_id = recorder.run_id
        # The manifest exists (status running) as soon as the recorder opens.
        manifest_file = runlog.manifest_path(out_root, run_id)
        assert manifest_file.is_file()
        assert runlog.load_manifest(out_root, run_id)["status"] == "running"

        recorder.add_step("baseline", stage="baseline", targets=["property-a"], duration_s=0.5)
        recorder.add_step("portfolio", stage="portfolio", targets=["property-a"], duration_s=1.25)
        recorder.finish(status="ok")

    manifest = runlog.load_manifest(out_root, run_id)
    assert manifest["manifest_version"] == runlog.MANIFEST_VERSION
    assert manifest["run_id"] == run_id
    assert manifest["run_name"] == "pipeline"
    assert manifest["status"] == "ok"
    assert manifest["started_at"] and manifest["finished_at"] and manifest["duration_s"] >= 0
    assert manifest["args"] == {"stage": "all"}
    assert "commit" in manifest["git"]
    assert manifest["environment"]["python"]
    assert [s["seq"] for s in manifest["steps"]] == [1, 2]
    assert [s["name"] for s in manifest["steps"]] == ["baseline", "portfolio"]
    assert manifest["steps"][1]["duration_s"] == 1.25

    lines = runlog.index_path(out_root).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["run_id"] == run_id
    assert entry["status"] == "ok"
    assert entry["step_count"] == 2
    assert entry["failed_steps"] == 0
    assert entry["manifest"] == f"runs/{run_id}/manifest.json"


def test_recorder_records_exception_as_failed(tmp_path):
    """An exception inside the context still closes the record, as failed."""
    out_root = tmp_path / "out"
    with pytest.raises(RuntimeError):
        with runlog.RunRecorder(out_root, name="pipeline") as recorder:
            recorder.add_step("baseline", stage="baseline")
            raise RuntimeError("boom")

    manifest = runlog.load_manifest(out_root, recorder.run_id)
    assert manifest["status"] == "failed"
    entries = [json.loads(line) for line in runlog.index_path(out_root).read_text(encoding="utf-8").splitlines()]
    assert len(entries) == 1
    assert entries[0]["status"] == "failed"


def test_index_is_append_only_in_run_order(tmp_path):
    """Two finished runs append two lines, newest last."""
    out_root = tmp_path / "out"
    ids = []
    for _ in range(2):
        with runlog.RunRecorder(out_root, name="pipeline") as recorder:
            recorder.finish(status="ok")
            ids.append(recorder.run_id)

    entries = [json.loads(line) for line in runlog.index_path(out_root).read_text(encoding="utf-8").splitlines()]
    assert [e["run_id"] for e in entries] == ids


# ------------------------------------------------------------------ ordering


def test_order_portfolio_entries_keeps_file_order_without_sequence():
    """Without any sequence key the file order is unchanged, as before."""
    entries = [{"name": "A"}, {"name": "B"}, {"name": "C"}]
    assert [e["name"] for e in portfolio.order_portfolio_entries(entries)] == ["A", "B", "C"]


def test_order_portfolio_entries_uses_sequence_then_file_order():
    """Sequenced entries run first in sequence order; unsequenced follow in file order."""
    entries = [
        {"name": "A"},
        {"name": "B", "sequence": 20},
        {"name": "C"},
        {"name": "D", "sequence": 10},
    ]
    ordered = portfolio.order_portfolio_entries(entries)
    assert [e["name"] for e in ordered] == ["D", "B", "A", "C"]


def test_order_portfolio_entries_breaks_ties_by_file_order():
    """Equal sequences keep file order."""
    entries = [{"name": "A", "sequence": 5}, {"name": "B", "sequence": 5}]
    assert [e["name"] for e in portfolio.order_portfolio_entries(entries)] == ["A", "B"]


def test_order_portfolio_entries_rejects_non_integer_sequence():
    """A bad sequence fails loudly instead of silently reordering the run."""
    entries = [{"name": "A", "sequence": 1}, {"name": "Broken", "sequence": "first"}]
    with pytest.raises(ValueError, match="Broken"):
        portfolio.order_portfolio_entries(entries)


# ------------------------------------------------------------------- pipeline


def _sequence(output: str):
    """Parse the numbered sequence rows out of a printed plan."""
    rows = []
    for line in output.splitlines():
        match = re.match(r"^\s+(\d+)\.\s+(\S+)\s+(\S+)$", line)
        if match:
            rows.append((int(match.group(1)), match.group(2), match.group(3)))
    return rows


def test_dry_run_plan_lists_the_sequence_and_writes_nothing(tmp_path, capsys):
    """The dry run prints the ordered sequence and creates no files."""
    entries = [
        _sample_entry("Property A"),
        _sample_entry("Property C", property_kind="owned_outright", actuals=None),
    ]
    portfolio_path = _write_portfolio(tmp_path / "portfolio.yaml", entries)
    out_root = tmp_path / "out"

    code = pipeline.main(["--portfolio", str(portfolio_path), "--out", str(out_root), "--dry-run"])

    assert code == 0
    out = capsys.readouterr().out
    # The valuation-only property has no baseline; both run the engine; then rollup.
    assert _sequence(out) == [
        (1, "baseline", "property-a"),
        (2, "engine", "property-a"),
        (3, "engine", "property-c"),
        (4, "rollup", "portfolio"),
    ]
    assert "nothing was executed" in out
    assert not out_root.exists()


def test_sequence_key_reorders_the_plan(tmp_path, capsys):
    """A `sequence:` key reverses the declared order in the plan."""
    entries = [
        _sample_entry("Property A", sequence=20),
        _sample_entry("Property B", sequence=10),
    ]
    portfolio_path = _write_portfolio(tmp_path / "portfolio.yaml", entries)

    code = pipeline.main(
        ["--portfolio", str(portfolio_path), "--out", str(tmp_path / "out"), "--dry-run"]
    )

    assert code == 0
    assert _sequence(capsys.readouterr().out) == [
        (1, "baseline", "property-b"),
        (2, "baseline", "property-a"),
        (3, "engine", "property-b"),
        (4, "engine", "property-a"),
        (5, "rollup", "portfolio"),
    ]


def test_stage_baseline_plan_has_only_the_baseline_step(tmp_path, capsys):
    """--stage baseline runs only the baseline stage."""
    entries = [
        _sample_entry("Property A"),
        _sample_entry("Property C", property_kind="owned_outright", actuals=None),
    ]
    portfolio_path = _write_portfolio(tmp_path / "portfolio.yaml", entries)

    code = pipeline.main(
        ["--portfolio", str(portfolio_path), "--out", str(tmp_path / "out"), "--stage", "baseline", "--dry-run"]
    )

    assert code == 0
    assert _sequence(capsys.readouterr().out) == [(1, "baseline", "property-a")]


def test_only_runs_the_portfolio_stage_for_one_property(tmp_path, capsys):
    """--only skips the baseline stage and plans one engine step plus the rollup."""
    entries = [_sample_entry("Property A"), _sample_entry("Property B")]
    portfolio_path = _write_portfolio(tmp_path / "portfolio.yaml", entries)

    code = pipeline.main(
        ["--portfolio", str(portfolio_path), "--out", str(tmp_path / "out"), "--only", "Property B", "--dry-run"]
    )

    captured = capsys.readouterr()
    assert code == 0
    assert _sequence(captured.out) == [(1, "engine", "property-b"), (2, "rollup", "portfolio")]
    assert "portfolio stage only" in captured.err


def test_missing_portfolio_returns_2(tmp_path, capsys):
    """A portfolio path that does not exist is a usage error, not a traceback."""
    code = pipeline.main(["--portfolio", str(tmp_path / "nope.yaml"), "--out", str(tmp_path / "out")])
    assert code == 2
    assert "not found" in capsys.readouterr().err


def test_unknown_only_property_returns_2(tmp_path, capsys):
    """--only naming an unknown property is a usage error."""
    portfolio_path = _write_portfolio(tmp_path / "portfolio.yaml", [_sample_entry("Property A")])
    code = pipeline.main(
        ["--portfolio", str(portfolio_path), "--out", str(tmp_path / "out"), "--only", "Nope", "--dry-run"]
    )
    assert code == 2
    assert "no enabled portfolio entry" in capsys.readouterr().err


def test_pipeline_runs_both_stages_and_records_the_run(tmp_path, monkeypatch):
    """End to end: both stages run, outputs land, and the manifest records them."""
    # The stage commands are `python -m tools.x`, so run from the repo root.
    monkeypatch.chdir(REPO_ROOT)
    portfolio_path = _write_portfolio(tmp_path / "portfolio.yaml", [_sample_entry("Property A")])
    out_root = tmp_path / "out"

    code = pipeline.main(["--portfolio", str(portfolio_path), "--out", str(out_root)])

    assert code == 0
    # The real outputs of both stages are present, in the organised layout:
    # the summary page and folder guide at the root, portfolio-wide reports in
    # portfolio/, each property's model outputs in its folder and its frozen
    # baseline in baseline/.
    assert (out_root / "start_here.html").is_file()
    assert (out_root / "README.txt").is_file()
    assert (out_root / "property-a" / "property-a_model.xlsx").is_file()
    assert (out_root / "property-a" / "csv" / "schedule_monthly.csv").is_file()
    assert (out_root / "property-a" / "baseline" / "baseline_kpis.xlsx").is_file()
    assert (out_root / "property-a" / "baseline" / "csv" / "baseline_monthly.csv").is_file()
    assert (out_root / "portfolio" / "portfolio_summary.xlsx").is_file()
    assert (out_root / "portfolio" / "csv" / "portfolio_summary.csv").is_file()
    assert sorted(p.name for p in out_root.iterdir()) == [
        "README.txt", "portfolio", "property-a", "runs", "start_here.html",
    ]

    manifests = list((out_root / "runs").glob("*/manifest.json"))
    assert len(manifests) == 1
    manifest = json.loads(manifests[0].read_text(encoding="utf-8"))
    assert manifest["status"] == "ok"
    assert [s["name"] for s in manifest["steps"]] == ["baseline", "portfolio"]
    assert [s["seq"] for s in manifest["steps"]] == [1, 2]
    assert all(s["status"] == "ok" for s in manifest["steps"])
    assert all(s["detail"]["returncode"] == 0 for s in manifest["steps"])
    assert manifest["steps"][0]["targets"] == ["property-a"]
    assert manifest["steps"][1]["targets"] == ["property-a"]

    baseline_outputs = {o["path"] for o in manifest["steps"][0]["outputs"]}
    assert {
        "portfolio/portfolio_baseline_kpis.xlsx",
        "property-a/baseline/baseline_kpis.xlsx",
        "property-a/baseline/csv/baseline_monthly.csv",
    } <= baseline_outputs
    portfolio_outputs = {o["path"] for o in manifest["steps"][1]["outputs"]}
    assert {
        "property-a/property-a_model.xlsx",
        "property-a/csv/schedule_monthly.csv",
        "portfolio/portfolio_summary.xlsx",
        "portfolio/csv/portfolio_summary.csv",
        "start_here.html",
        "README.txt",
    } <= portfolio_outputs
    # Every recorded output is fingerprinted, and the inputs are recorded too.
    assert all(len(o["sha256"]) == 64 and o["bytes"] > 0 for o in manifest["steps"][1]["outputs"])
    assert any(i["path"].endswith("portfolio.yaml") for i in manifest["steps"][0]["inputs"])
    assert any(i["path"].endswith("inputs.sample.yaml") for i in manifest["steps"][0]["inputs"])

    entries = [
        json.loads(line)
        for line in (out_root / "runs" / "index.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(entries) == 1
    assert entries[0]["status"] == "ok"
    assert entries[0]["step_count"] == 2
    assert entries[0]["failed_steps"] == 0
    # Every recorded fingerprint equals the bytes actually on disk.
    for output in manifest["steps"][1]["outputs"]:
        assert output["sha256"] == runlog.sha256_file(out_root / output["path"])
    # The run record itself is never listed as a stage output.
    assert all(not o["path"].startswith("runs/") for s in manifest["steps"] for o in s["outputs"])


def test_failed_stage_is_recorded_and_stops_the_run(tmp_path, monkeypatch):
    """A stage that fails is recorded as failed, the run stops, and the exit code is 1."""
    monkeypatch.chdir(REPO_ROOT)
    missing = tmp_path / "missing"
    entry = {
        "name": "Broken",
        "property_kind": "investment",
        "inputs": str(missing / "inputs.yaml"),
        "actuals": str(missing / "actuals.csv"),
        "enabled": True,
        "out_dir": "broken",
    }
    portfolio_path = _write_portfolio(tmp_path / "portfolio.yaml", [entry])
    out_root = tmp_path / "out"

    code = pipeline.main(["--portfolio", str(portfolio_path), "--out", str(out_root)])

    assert code == 1
    manifest = json.loads(next((out_root / "runs").glob("*/manifest.json")).read_text(encoding="utf-8"))
    assert manifest["status"] == "failed"
    # The run stopped at the first failure, so only the baseline step is recorded.
    assert len(manifest["steps"]) == 1
    assert manifest["steps"][0]["stage"] == "baseline"
    assert manifest["steps"][0]["status"] == "failed"
    assert manifest["steps"][0]["detail"]["returncode"] != 0

    entries = [
        json.loads(line)
        for line in (out_root / "runs" / "index.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(entries) == 1
    assert entries[0]["status"] == "failed"
    assert entries[0]["failed_steps"] == 1


def test_pipeline_dry_run_survives_a_legacy_console_code_page(tmp_path):
    """The pipeline's console output stays printable on a cp1252 console."""
    portfolio_path = _write_portfolio(tmp_path / "portfolio.yaml", [_sample_entry("Property A")])
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "cp1252"
    env.pop("PYTHONUTF8", None)

    result = subprocess.run(
        [
            sys.executable, "-m", "tools.pipeline",
            "--portfolio", str(portfolio_path),
            "--out", str(tmp_path / "out"),
            "--dry-run",
        ],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        errors="replace",
    )

    assert "UnicodeEncodeError" not in result.stderr, result.stderr[-1500:]
    assert result.returncode == 0, result.stderr[-1500:]


def test_only_with_stage_baseline_is_a_usage_error(tmp_path, capsys):
    """--only cannot combine with the baseline stage, which covers the whole portfolio."""
    portfolio_path = _write_portfolio(tmp_path / "portfolio.yaml", [_sample_entry("Property A")])
    code = pipeline.main(
        [
            "--portfolio", str(portfolio_path),
            "--out", str(tmp_path / "out"),
            "--only", "Property A",
            "--stage", "baseline",
            "--dry-run",
        ]
    )
    assert code == 2
    assert "baseline stage covers the whole portfolio" in capsys.readouterr().err


def test_baseline_stage_with_no_mortgage_properties_has_nothing_to_run(tmp_path, capsys):
    """A portfolio of valuation-only properties has no baseline to build; the pipeline says so."""
    entries = [_sample_entry("Property C", property_kind="owned_outright", actuals=None)]
    portfolio_path = _write_portfolio(tmp_path / "portfolio.yaml", entries)
    out_root = tmp_path / "out"

    code = pipeline.main(
        ["--portfolio", str(portfolio_path), "--out", str(out_root), "--stage", "baseline"]
    )

    assert code == 0
    assert "nothing to run" in capsys.readouterr().err
    assert not out_root.exists()


def test_stage_baseline_executes_and_records_only_the_baseline_step(tmp_path, monkeypatch):
    """--stage baseline runs the baseline tool only and records that one step."""
    monkeypatch.chdir(REPO_ROOT)
    portfolio_path = _write_portfolio(tmp_path / "portfolio.yaml", [_sample_entry("Property A")])
    out_root = tmp_path / "out"

    code = pipeline.main(
        ["--portfolio", str(portfolio_path), "--out", str(out_root), "--stage", "baseline"]
    )

    assert code == 0
    # The baseline artefacts are there; the portfolio-stage artefacts are not.
    assert (out_root / "property-a" / "baseline" / "baseline_kpis.xlsx").is_file()
    assert (out_root / "property-a" / "baseline" / "csv" / "baseline_monthly.csv").is_file()
    assert not (out_root / "property-a" / "property-a_model.xlsx").exists()
    assert not (out_root / "portfolio" / "portfolio_summary.xlsx").exists()

    manifest = json.loads(next((out_root / "runs").glob("*/manifest.json")).read_text(encoding="utf-8"))
    assert manifest["status"] == "ok"
    assert [s["name"] for s in manifest["steps"]] == ["baseline"]
    assert manifest["steps"][0]["targets"] == ["property-a"]


def test_only_executes_the_portfolio_stage_for_one_property(tmp_path, monkeypatch):
    """--only runs the engine and rollup for one property and skips the baseline stage."""
    monkeypatch.chdir(REPO_ROOT)
    entries = [_sample_entry("Property A"), _sample_entry("Property B")]
    portfolio_path = _write_portfolio(tmp_path / "portfolio.yaml", entries)
    out_root = tmp_path / "out"

    code = pipeline.main(
        ["--portfolio", str(portfolio_path), "--out", str(out_root), "--only", "Property B"]
    )

    assert code == 0
    assert (out_root / "property-b" / "property-b_model.xlsx").is_file()
    # Property A was not run and no baseline was built for anyone.
    assert not (out_root / "property-a" / "property-a_model.xlsx").exists()
    assert not (out_root / "property-b" / "baseline").exists()
    summary = pd.read_csv(out_root / "portfolio" / "csv" / "portfolio_summary.csv")
    assert list(summary["property_name"]) == ["Property B"]

    manifest = json.loads(next((out_root / "runs").glob("*/manifest.json")).read_text(encoding="utf-8"))
    assert [s["name"] for s in manifest["steps"]] == ["portfolio"]
    assert manifest["steps"][0]["targets"] == ["property-b"]


def test_two_runs_append_two_index_lines_and_keep_both_manifests(tmp_path, monkeypatch):
    """Each finished run keeps its own manifest and appends one line to the index."""
    monkeypatch.chdir(REPO_ROOT)
    portfolio_path = _write_portfolio(tmp_path / "portfolio.yaml", [_sample_entry("Property A")])
    out_root = tmp_path / "out"

    # Two baseline-only runs keep this quick; the index and manifests are the subject.
    for _ in range(2):
        code = pipeline.main(
            ["--portfolio", str(portfolio_path), "--out", str(out_root), "--stage", "baseline"]
        )
        assert code == 0

    entries = [
        json.loads(line)
        for line in (out_root / "runs" / "index.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(entries) == 2
    assert entries[0]["run_id"] != entries[1]["run_id"]
    manifests = list((out_root / "runs").glob("*/manifest.json"))
    assert len(manifests) == 2
    manifest_ids = sorted(json.loads(p.read_text(encoding="utf-8"))["run_id"] for p in manifests)
    assert manifest_ids == sorted(entry["run_id"] for entry in entries)


def test_stage_outputs_scopes_by_stage_and_never_counts_the_run_record(tmp_path):
    """Stage outputs are the files each stage owns; the run record is excluded."""
    property_dir = tmp_path / "property-a"
    (property_dir / "csv").mkdir(parents=True)
    (property_dir / "baseline" / "csv").mkdir(parents=True)
    (property_dir / "property-a_model.xlsx").write_bytes(b"workbook")
    (property_dir / "csv" / "schedule_monthly.csv").write_text("a\n", encoding="utf-8")
    (property_dir / "baseline" / "baseline_kpis.xlsx").write_bytes(b"baseline workbook")
    (property_dir / "baseline" / "csv" / "baseline_monthly.csv").write_text("b\n", encoding="utf-8")
    portfolio_dir = tmp_path / "portfolio"
    (portfolio_dir / "csv").mkdir(parents=True)
    (portfolio_dir / "portfolio_summary.xlsx").write_bytes(b"rollup workbook")
    (portfolio_dir / "portfolio_baseline_kpis.xlsx").write_bytes(b"rollup baseline workbook")
    (portfolio_dir / "csv" / "portfolio_summary.csv").write_text("p\n", encoding="utf-8")
    (tmp_path / "start_here.html").write_text("<h1>summary</h1>", encoding="utf-8")
    (tmp_path / "README.txt").write_text("guide\n", encoding="utf-8")
    run_dir = tmp_path / "runs" / "20260101T000000Z-abcdef"
    run_dir.mkdir(parents=True)
    (run_dir / "manifest.json").write_text("{}", encoding="utf-8")

    baseline = {p.name for p in pipeline.stage_outputs(tmp_path, "baseline", ["property-a"])}
    portfolio = {p.name for p in pipeline.stage_outputs(tmp_path, "portfolio", ["property-a"])}

    assert baseline == {"baseline_kpis.xlsx", "baseline_monthly.csv", "portfolio_baseline_kpis.xlsx"}
    assert {
        "property-a_model.xlsx",
        "schedule_monthly.csv",
        "portfolio_summary.xlsx",
        "portfolio_summary.csv",
        "start_here.html",
        "README.txt",
    } <= portfolio
    assert "manifest.json" not in baseline and "manifest.json" not in portfolio


def test_legacy_output_locations_are_cleaned_on_the_next_run(tmp_path, monkeypatch):
    """Old-layout copies are removed when a run writes the organised layout."""
    monkeypatch.chdir(REPO_ROOT)
    portfolio_path = _write_portfolio(tmp_path / "portfolio.yaml", [_sample_entry("Property A")])
    out_root = tmp_path / "out"
    legacy_prop = out_root / "property-a"
    (legacy_prop / "csv").mkdir(parents=True)
    (legacy_prop / "baseline_kpis.xlsx").write_bytes(b"old")
    (legacy_prop / "baseline.effective.inputs.yaml").write_text("old", encoding="utf-8")
    (legacy_prop / "csv" / "baseline_monthly.csv").write_text("old", encoding="utf-8")
    (out_root / "portfolio_baseline_kpis.xlsx").write_bytes(b"old")
    (out_root / "portfolio_summary.xlsx").write_bytes(b"old")
    (out_root / "csv").mkdir()
    (out_root / "csv" / "portfolio_summary.csv").write_text("old", encoding="utf-8")
    (out_root / "csv" / "portfolio_totals_by_currency.csv").write_text("old", encoding="utf-8")

    code = pipeline.main(["--portfolio", str(portfolio_path), "--out", str(out_root)])

    assert code == 0
    assert not (legacy_prop / "baseline_kpis.xlsx").exists()
    assert not (legacy_prop / "baseline.effective.inputs.yaml").exists()
    assert not (legacy_prop / "csv" / "baseline_monthly.csv").exists()
    assert not (out_root / "portfolio_baseline_kpis.xlsx").exists()
    assert not (out_root / "portfolio_summary.xlsx").exists()
    assert not (out_root / "csv").exists()
    assert (out_root / "portfolio" / "portfolio_summary.xlsx").is_file()
    assert (out_root / "portfolio" / "csv" / "portfolio_summary.csv").is_file()
    assert (out_root / "property-a" / "baseline" / "baseline_kpis.xlsx").is_file()


def test_deleted_output_folder_is_recreated_at_the_configured_path(tmp_path, monkeypatch):
    """A configured out folder deleted by hand is recreated, not silently moved."""
    monkeypatch.chdir(REPO_ROOT)
    portfolio_path = _write_portfolio(tmp_path / "portfolio.yaml", [_sample_entry("Property A")])
    deleted_out = tmp_path / "drive" / "out"  # deleted by hand: does not exist
    monkeypatch.setenv("MORTGAGE_OUT_DIR", str(deleted_out))

    code = pipeline.main(["--portfolio", str(portfolio_path)])

    assert code == 0
    assert (deleted_out / "portfolio" / "portfolio_summary.xlsx").is_file()
    assert (deleted_out / "property-a" / "property-a_model.xlsx").is_file()
    assert (deleted_out / "start_here.html").is_file()


def test_slug_falls_back_to_name_then_property():
    """An entry's out_dir wins; otherwise the name is slugified, falling back to 'property'."""
    assert pipeline._slug({"name": "Property A"}) == "property-a"
    assert pipeline._slug({"name": "Property A", "out_dir": "custom-dir"}) == "custom-dir"
    assert pipeline._slug({"name": "!!!"}) == "property"


