# tools/rebaseline_golden.py
"""Re-capture the committed golden-master fixtures from the bundled sample run.

Finance-readable summary
------------------------
The golden master (tests/test_golden_master.py) locks the sample run's outputs
so a refactor can be proven not to move a number or a date. When a change is
meant to move them (a functional fix, a calendar update, a schema change) this
tool regenerates the locked fixtures from the real CLI pipeline and lists
exactly which files moved. It is a deliberate, reviewed step, never automatic.

Usage
-----
    python -m tools.rebaseline_golden            # dry run: list what would change
    python -m tools.rebaseline_golden --apply    # rewrite the locked fixtures

It runs the same two commands as the golden test (tools.baseline then
tools.portfolio on data_sample/) into a throwaway folder, so the repo's own
out/ folder is never touched. What it regenerates: the per-property CSV files
the golden master compares, the portfolio rollup CSV, the per-property Summary
sheet values (summary.csv), and the baseline effective-inputs YAML snapshot.

After applying: review `git diff tests/fixtures/golden`, confirm the changes
are confined to what you intended, then run `pytest`.
"""
from __future__ import annotations

import argparse
import csv
import io
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List

# Make the repo root importable when run as `python tools/rebaseline_golden.py`.
_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

SAMPLE_DIR = _REPO_ROOT / "data_sample"
SAMPLE_PORTFOLIO = SAMPLE_DIR / "portfolio.yaml"
GOLDEN_DIR = _REPO_ROOT / "tests" / "fixtures" / "golden"

# The lock manifest. Mirrors tests/test_golden_master.py, which compares these
# files; keep the two in step when a locked file is added or removed.
CSV_SUBDIR = "csv"
# Runtime layout: model CSVs under <scope>/csv/, baseline CSVs and the effective
# inputs under <scope>/baseline/, the rollup under portfolio/csv/.
BASELINE_DIRNAME = "baseline"
PORTFOLIO_OUT_DIRNAME = "portfolio"
BASELINE_CSV_FILES = [
    "baseline_monthly.csv",
    "baseline_reconcile.csv",
    "baseline_events_daily.csv",
]
BASELINE_CSV_SCOPES = ["property-a", "property-b"]
MODEL_COMMON_CSV_FILES = [
    "schedule_monthly.csv",
    "reconcile.csv",
    "events_daily.csv",
]
TAX_CSV_FILES = ["tax_year.csv", "tax_audit.csv"]
VALUATION_ONLY_CSV_FILES = ["valuation_schedule.csv"]
PROPERTY_MODEL_CSV_FILES = {
    "property-a": MODEL_COMMON_CSV_FILES + TAX_CSV_FILES,
    "property-b": MODEL_COMMON_CSV_FILES,
    "property-c": VALUATION_ONLY_CSV_FILES,
}
ROOT_CSV_FILES = ["portfolio_summary.csv"]
SUMMARY_SCOPES = ["property-a", "property-b", "property-c"]
SUMMARY_FILE = "summary.csv"
YAML_FILE = "baseline.effective.inputs.yaml"
BASELINE_INPUTS_SCOPES = ["property-a", "property-b"]


def _read_text(path: Path) -> str:
    """Read a text file with newlines normalised to LF for comparison."""
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _write_text_lf(path: Path, text: str) -> None:
    """Write text with LF line endings; the fixtures are pinned to LF."""
    path.parent.mkdir(parents=True, exist_ok=True)
    normalised = text.replace("\r\n", "\n")
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(normalised)


def _run_pipeline(out_dir: Path) -> None:
    """Run the two sample CLIs into ``out_dir``, mirroring the golden test.

    The data and output locations are forced through the environment, exactly
    as the golden master does, so a developer's paths.local.yaml never leaks
    into the captured fixtures.
    """
    env = dict(os.environ)
    env["MORTGAGE_DATA_DIR"] = str(SAMPLE_DIR)
    env["MORTGAGE_OUT_DIR"] = str(out_dir)
    # UTF-8 stdio keeps the CLIs portable when the output is a Windows pipe.
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    for module in ("tools.baseline", "tools.portfolio"):
        subprocess.run(
            [
                sys.executable,
                "-m",
                module,
                "--portfolio",
                str(SAMPLE_PORTFOLIO),
                "--out",
                str(out_dir),
            ],
            cwd=str(_REPO_ROOT),
            env=env,
            check=True,
        )


def _summary_pairs(workbook_path: Path) -> List[tuple]:
    """Read a workbook's Summary sheet as (metric, value) text pairs.

    Mirrors tests/test_golden_master.py: dates become ISO strings, a missing
    value becomes an empty string, and everything else keeps its full
    precision, so the lock is independent of Excel's display formatting.
    """
    from openpyxl import load_workbook

    wb = load_workbook(workbook_path, read_only=True)
    try:
        ws = wb["Summary"]
        pairs: List[tuple] = []
        for metric, value in ws.iter_rows(values_only=True):
            if hasattr(value, "date"):
                value = value.date().isoformat()
            elif value is None:
                value = ""
            else:
                value = str(value)
            pairs.append((str(metric), value))
        return pairs
    finally:
        wb.close()


def _summary_csv_text(workbook_path: Path) -> str:
    """Return the ``Metric,Value`` CSV text for a workbook's Summary sheet."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    for metric, value in _summary_pairs(workbook_path):
        writer.writerow([metric, value])
    return buffer.getvalue()


def collect_produced(out_dir: Path) -> Dict[Path, str]:
    """Map each locked fixture path to the freshly produced text for it.

    The produced side lives at the runtime layout: model CSVs under
    ``<scope>/csv/``, baseline CSVs and the effective inputs under
    ``<scope>/baseline/``, the rollup under ``portfolio/csv/``, and the
    workbooks at their roots; the fixture side is the committed path under
    tests/fixtures/golden/.
    """
    produced: Dict[Path, str] = {}

    for scope, names in PROPERTY_MODEL_CSV_FILES.items():
        for name in names:
            source = out_dir / scope / CSV_SUBDIR / name
            produced[GOLDEN_DIR / scope / name] = _read_text(source)

    for scope in BASELINE_CSV_SCOPES:
        for name in BASELINE_CSV_FILES:
            source = out_dir / scope / BASELINE_DIRNAME / CSV_SUBDIR / name
            produced[GOLDEN_DIR / scope / name] = _read_text(source)

    for name in ROOT_CSV_FILES:
        produced[GOLDEN_DIR / name] = _read_text(
            out_dir / PORTFOLIO_OUT_DIRNAME / CSV_SUBDIR / name
        )

    for scope in SUMMARY_SCOPES:
        workbook = out_dir / scope / f"{scope}_model.xlsx"
        produced[GOLDEN_DIR / scope / SUMMARY_FILE] = _summary_csv_text(workbook)

    for scope in BASELINE_INPUTS_SCOPES:
        produced[GOLDEN_DIR / scope / YAML_FILE] = _read_text(
            out_dir / scope / BASELINE_DIRNAME / YAML_FILE
        )

    return produced


def main(argv=None) -> int:
    """CLI entry point: dry run by default, --apply rewrites the fixtures."""
    parser = argparse.ArgumentParser(
        description="Re-capture the committed golden fixtures from the bundled sample run."
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="rewrite the locked fixtures (default is a dry run that lists what would change)",
    )
    args = parser.parse_args(argv)

    with tempfile.TemporaryDirectory(prefix="mortflow_golden_") as tmp:
        out_dir = Path(tmp) / "out"
        _run_pipeline(out_dir)
        produced = collect_produced(out_dir)

    changed: List[Path] = []
    new_files: List[Path] = []
    for fixture, text in sorted(produced.items()):
        if not fixture.exists():
            new_files.append(fixture)
        elif _read_text(fixture) != text:
            changed.append(fixture)

    mode = "apply" if args.apply else "dry run"
    print(
        f"[rebaseline] {mode}: {len(changed)} locked fixture(s) changed, "
        f"{len(new_files)} new"
    )
    for fixture in changed:
        print(f"  changed: {fixture.relative_to(_REPO_ROOT).as_posix()}")
    for fixture in new_files:
        print(f"  new:     {fixture.relative_to(_REPO_ROOT).as_posix()}")

    if args.apply:
        for fixture in changed + new_files:
            _write_text_lf(fixture, produced[fixture])
        print(
            f"[rebaseline] rewrote {len(changed) + len(new_files)} fixture(s); "
            "review git diff tests/fixtures/golden, then run pytest"
        )
        return 0

    if changed or new_files:
        print("[rebaseline] dry run only. Re-run with --apply to rewrite the locked fixtures.")
        return 1

    print("[rebaseline] every locked fixture is up to date.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
