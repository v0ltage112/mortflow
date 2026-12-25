# tools/pipeline.py
"""Run the mortgage pipeline end to end and record what happened.

Finance-readable summary
------------------------
This is the single button that runs the whole workflow in its fixed order:
first the contract-only baselines, then the portfolio run (one engine run per
property followed by the portfolio rollup). It writes the same outputs those
two tools always wrote, and additionally records the run: an id, the ordered
list of stages, the inputs and outputs with a fingerprint for each, how long
each stage took, the code version, and whether it succeeded. That record is
``<out>/runs/<run_id>/manifest.json`` plus one line in ``<out>/runs/index.jsonl``.

Use ``--dry-run`` to print the ordered plan without running or writing anything.

Technical summary
-----------------
``build_stages`` turns the portfolio into the ordered stage commands
(``baseline`` then ``portfolio``); ``format_plan`` renders the per-property
sequence and the commands that carry it; ``run_pipeline`` executes the stages in
order, records one manifest step per stage invocation and finalises the run
(ok or failed). The stages are the existing CLIs, so a pipeline run and a manual
run produce identical files. Run ids and timestamps live only in the manifest
and the index, never in a locked CSV or workbook.

Usage:
    python -m tools.pipeline
    python -m tools.pipeline --portfolio data/portfolio.yaml --out out --dry-run
    python -m tools.pipeline --stage portfolio --only "Property A"
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from src.engine.helpers import slugify
from src.engine.kinds import is_valuation_only_entry
from src.paths import (
    BASELINE_DIRNAME,
    PORTFOLIO_OUT_DIRNAME,
    resolve_data_dir,
    resolve_out_dir,
    resolve_relative,
)
from src.runlog import RunRecorder, file_records, utc_now
from tools.portfolio import load_portfolio, order_portfolio_entries


@dataclass(frozen=True)
class StageCommand:
    """One command the pipeline executes, and the sequence it carries.

    ``steps`` is the ordered ``(stage label, target)`` sequence this command
    runs: a baseline command carries one ``baseline`` step per mortgage
    property; the portfolio command carries an ``engine`` step per property
    followed by the ``rollup`` step.
    """

    key: str
    title: str
    command: List[str]
    targets: List[str]
    steps: List[Tuple[str, str]]
    inputs: List[Path]


def _slug(entry: Dict) -> str:
    """Return the output-folder slug for one portfolio entry.

    Finance note: the slug is how a property is identified in the output tree
    and in the run record, so the plan and the files agree.
    """
    explicit = entry.get("out_dir")
    if explicit:
        return str(explicit)
    return slugify(str(entry.get("name", ""))) or "property"


def _entry_inputs(portfolio_path: Path, entry: Dict) -> List[Path]:
    """Return the input files a portfolio entry reads (inputs, and actuals if any)."""
    paths: List[Path] = []
    if entry.get("inputs"):
        paths.append(resolve_relative(portfolio_path, entry["inputs"]))
    if entry.get("actuals"):
        paths.append(resolve_relative(portfolio_path, entry["actuals"]))
    return paths


def build_stages(
    portfolio_path: Path,
    out_root: Path,
    entries: List[Dict],
    stage: str = "all",
    only: Optional[str] = None,
) -> List[StageCommand]:
    """Return the ordered stage commands for the requested selection.

    Finance note: the pipeline always runs in the same shape: baselines first
    (the contract-only reference), then the portfolio run (engine per property,
    then the rollup). ``stage`` narrows that to one half, and ``only`` narrows
    the portfolio stage to a single property. The baseline stage covers the
    whole portfolio, so it is skipped when ``only`` is given.
    """
    stages: List[StageCommand] = []
    mortgage = [e for e in entries if not is_valuation_only_entry(e)]

    if stage in ("all", "baseline") and only is None and mortgage:
        slugs = [_slug(e) for e in mortgage]
        stages.append(
            StageCommand(
                key="baseline",
                title="baseline",
                command=[
                    sys.executable, "-m", "tools.baseline",
                    "--portfolio", str(portfolio_path),
                    "--out", str(out_root),
                ],
                targets=slugs,
                steps=[("baseline", slug) for slug in slugs],
                inputs=[portfolio_path] + [p for e in mortgage for p in _entry_inputs(portfolio_path, e)],
            )
        )

    if stage in ("all", "portfolio"):
        slugs = [_slug(e) for e in entries]
        command = [
            sys.executable, "-m", "tools.portfolio",
            "--portfolio", str(portfolio_path),
            "--out", str(out_root),
        ]
        if only is not None:
            command += ["--only", only]
        stages.append(
            StageCommand(
                key="portfolio",
                title="portfolio",
                command=command,
                targets=slugs,
                steps=[("engine", slug) for slug in slugs] + [("rollup", "portfolio")],
                inputs=[portfolio_path] + [p for e in entries for p in _entry_inputs(portfolio_path, e)],
            )
        )
    return stages


def format_plan(portfolio_path: Path, out_root: Path, stages: List[StageCommand]) -> str:
    """Return the human-readable ordered plan for a set of stage commands.

    Finance note: this is the "what will run, in what order" view. The sequence
    lists every property-level step (baseline, engine, rollup) in the order it
    happens; the stages below it show the commands that carry that sequence.
    """
    lines = [
        "Pipeline plan",
        f"  portfolio : {portfolio_path}",
        f"  out       : {out_root}",
        "",
        "Sequence (execution order):",
    ]
    seq = 0
    for stage in stages:
        for label, target in stage.steps:
            seq += 1
            lines.append(f"  {seq}. {label:<8} {target}")
    lines += ["", "Stages (commands that carry the sequence):"]
    for index, stage in enumerate(stages, start=1):
        lines.append(f"  [{index}] {stage.key}  targets: {', '.join(stage.targets)}")
        lines.append(f"      {' '.join(stage.command)}")
    return "\n".join(lines)


def stage_outputs(out_root: Path, stage_key: str, slugs: List[str]) -> List[Path]:
    """Return the files a stage owns once it has run (sorted, deduplicated).

    Finance note: the baseline stage owns each property's ``baseline/`` folder
    (the frozen contract-only schedule, its KPI workbook and the effective
    inputs) plus ``portfolio/portfolio_baseline_kpis.xlsx``. The portfolio stage
    owns every other file under each property folder, plus the portfolio reports
    under ``portfolio/``, ``start_here.html`` and ``README.txt``. The run record
    lives under ``runs/`` and is never counted as stage output.
    """
    files: List[Path] = []
    portfolio_root = out_root / PORTFOLIO_OUT_DIRNAME
    if stage_key == "baseline":
        for slug in slugs:
            folder = out_root / slug / BASELINE_DIRNAME
            if folder.is_dir():
                files += [p for p in folder.rglob("*") if p.is_file()]
        files += [
            p for p in portfolio_root.glob("portfolio_baseline_kpis.xlsx")
            if p.is_file()
        ]
    else:
        for slug in slugs:
            folder = out_root / slug
            if folder.is_dir():
                files += [
                    p for p in folder.rglob("*")
                    if p.is_file()
                    and BASELINE_DIRNAME not in p.relative_to(folder).parts
                ]
        files += [p for p in portfolio_root.glob("portfolio_summary.xlsx") if p.is_file()]
        for name in ("portfolio_summary.csv", "portfolio_totals_by_currency.csv"):
            files += [p for p in portfolio_root.rglob(name) if p.is_file()]
        for name in ("start_here.html", "README.txt"):
            target = out_root / name
            if target.is_file():
                files.append(target)
    return sorted(set(files))


def run_pipeline(
    portfolio_path: Path,
    out_root: Path,
    stages: List[StageCommand],
    record_args: Optional[Dict] = None,
) -> Tuple[int, Path]:
    """Execute the stages in order, recording one manifest step per stage.

    Finance note: each stage is the real tool command, so a pipeline run writes
    exactly the files a manual run writes. The record captures the actual
    inputs read, the outputs written and the time each stage took, and marks
    the run failed (stopping at the first failure) if any stage fails.

    Returns ``(exit code, manifest path)``: 0 when every stage succeeded, 1 when
    a stage failed.
    """
    out_root.mkdir(parents=True, exist_ok=True)
    with RunRecorder(out_root, name="pipeline", args=record_args) as recorder:
        status = "ok"
        for stage in stages:
            started = utc_now()
            clock = time.perf_counter()
            result = subprocess.run(stage.command, check=False)
            elapsed = time.perf_counter() - clock
            step_status = "ok" if result.returncode == 0 else "failed"
            recorder.add_step(
                name=stage.title,
                stage=stage.key,
                status=step_status,
                started_at=started,
                duration_s=elapsed,
                targets=stage.targets,
                command=stage.command,
                inputs=file_records(stage.inputs, out_root),
                outputs=file_records(stage_outputs(out_root, stage.key, stage.targets), out_root),
                detail={"returncode": result.returncode},
            )
            if result.returncode != 0:
                status = "failed"
                break
        manifest_file = recorder.finish(status=status)
    return (0 if status == "ok" else 1), manifest_file


def main(argv: Optional[List[str]] = None) -> int:
    """Command-line entry point for ``python -m tools.pipeline``.

    ``argv`` defaults to the process arguments; passing a list lets a test drive
    the CLI without touching ``sys.argv``.
    """
    ap = argparse.ArgumentParser(
        description="Run the mortgage pipeline (baseline then portfolio) and record the run"
    )
    ap.add_argument(
        "--portfolio",
        type=Path,
        default=None,
        help="Path to portfolio.yaml (default: portfolio.yaml in the configured data folder)",
    )
    ap.add_argument("--out", type=Path, default=None, help="Output root (overrides config); runs land in <out>/runs")
    ap.add_argument(
        "--stage",
        choices=["all", "baseline", "portfolio"],
        default="all",
        help="Which stage(s) to run (default: all)",
    )
    ap.add_argument("--only", type=str, default=None, help="Run only this property name (portfolio stage only)")
    ap.add_argument("--dry-run", action="store_true", help="Print the ordered plan and exit without running anything")
    args = ap.parse_args(argv)

    data_dir = resolve_data_dir()
    if args.portfolio is None:
        workbook_path = data_dir / "mortflow.xlsx"
        if workbook_path.is_file():
            from tools.workbook import compile_workbook

            try:
                counts = compile_workbook(workbook_path, data_dir)
            except (ValueError, FileNotFoundError) as exc:
                print(
                    f"[pipeline] {workbook_path.name} could not be imported: {exc}",
                    file=sys.stderr,
                )
                return 2
            print(
                f"[pipeline] imported {workbook_path.name}: {counts['properties']} properties "
                f"-> {data_dir}"
            )
    portfolio_path = (
        Path(args.portfolio) if args.portfolio is not None else data_dir / "portfolio.yaml"
    )
    if not portfolio_path.is_file():
        print(f"[pipeline] portfolio file not found: {portfolio_path}", file=sys.stderr)
        return 2
    out_root = resolve_out_dir(str(args.out) if args.out is not None else None)

    port = load_portfolio(portfolio_path)
    entries = [e for e in port["properties"] if e.get("enabled", False)]
    entries = order_portfolio_entries(entries)
    if args.only is not None:
        entries = [e for e in entries if str(e.get("name", "")) == args.only]
        if not entries:
            print(f"[pipeline] no enabled portfolio entry named {args.only!r}", file=sys.stderr)
            return 2
        if args.stage == "baseline":
            print(
                "[pipeline] the baseline stage covers the whole portfolio; "
                "drop --only or use --stage portfolio",
                file=sys.stderr,
            )
            return 2
        # The baseline tool has no single-property mode on a portfolio, so with
        # --only the pipeline runs the portfolio stage alone.
        print("[pipeline] --only runs the portfolio stage only (baseline covers the whole portfolio)", file=sys.stderr)

    stages = build_stages(portfolio_path, out_root, entries, stage=args.stage, only=args.only)
    if not stages:
        print("[pipeline] nothing to run for this selection", file=sys.stderr)
        return 0

    print(format_plan(portfolio_path, out_root, stages))
    if args.dry_run:
        print("\n[dry run] nothing was executed and no files were written")
        return 0

    record_args = {
        "portfolio": str(portfolio_path),
        "out": str(out_root),
        "stage": args.stage,
        "only": args.only,
    }
    code, manifest_file = run_pipeline(portfolio_path, out_root, stages, record_args=record_args)
    print(f"[pipeline] run manifest: {manifest_file}")
    if code == 0:
        print(f"[pipeline] run complete; outputs under: {out_root}")
    else:
        print("[pipeline] run FAILED; see the stage output above and the manifest for detail", file=sys.stderr)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
