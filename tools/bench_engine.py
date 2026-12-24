# tools/bench_engine.py
"""Dev-only timing probe for the engine.

Finance-readable summary
------------------------
This script produces no model output and writes no files. It times the two
halves of a run for every mortgage property in a portfolio - reading the
configuration and the bank feed, then walking the loan day by day - so a
refactor can be shown to have made the engine faster while every reported
number stays exactly the same.

Technical summary
-----------------
Reads ``portfolio.yaml``, skips disabled entries and valuation-only entries (a
property with no ``actuals`` feed has no loan to simulate), and for each
remaining property loads inputs/actuals and calls ``run_engine`` a few times.
Reports the median load time and the median engine time. Dev-only: nothing in
the engine, the tools or the tests imports it.

Usage:
    python -m tools.bench_engine
    python -m tools.bench_engine --portfolio data_sample/portfolio.yaml --repeat 3
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
from pathlib import Path

import yaml

from src.engine import load_actuals, load_inputs, run_engine
from src.paths import resolve_relative


def _enabled_mortgage_entries(portfolio_path: Path) -> list:
    """Return the enabled portfolio entries that carry a bank actuals feed."""
    raw = yaml.safe_load(Path(portfolio_path).read_text(encoding="utf-8")) or {}
    entries = raw.get("properties") or []
    selected = []
    for entry in entries:
        if not entry.get("enabled", False):
            continue
        if not entry.get("actuals"):
            # A valuation-only property has no loan to simulate.
            continue
        selected.append(entry)
    return selected


def bench(portfolio_path: Path, repeat: int) -> None:
    """Time the load and the simulation for each enabled mortgage property."""
    entries = _enabled_mortgage_entries(portfolio_path)
    if not entries:
        print("[bench] no enabled mortgage properties found", file=sys.stderr)
        return
    print(f"{'property':<22} {'load_s':>8} {'engine_s':>9} {'months':>7} {'events':>7}")
    for entry in entries:
        inputs_path = resolve_relative(portfolio_path, entry["inputs"])
        actuals_path = resolve_relative(portfolio_path, entry["actuals"])
        load_times = []
        engine_times = []
        last_result = None
        for _ in range(max(1, repeat)):
            t0 = time.perf_counter()
            inputs = load_inputs(inputs_path)
            actuals = load_actuals(actuals_path)
            load_times.append(time.perf_counter() - t0)
            t1 = time.perf_counter()
            last_result = run_engine(inputs, actuals)
            engine_times.append(time.perf_counter() - t1)
        monthly, events = last_result[0], last_result[2]
        name = str(entry.get("name", entry.get("out_dir", "property")))
        print(
            f"{name:<22} {statistics.median(load_times):>8.3f} "
            f"{statistics.median(engine_times):>9.3f} "
            f"{len(monthly):>7} {len(events):>7}"
        )


def main() -> None:
    ap = argparse.ArgumentParser(description="Time engine load and simulation (dev-only)")
    ap.add_argument("--portfolio", type=Path, default=Path("data_sample/portfolio.yaml"))
    ap.add_argument("--repeat", type=int, default=3)
    args = ap.parse_args()
    bench(args.portfolio, args.repeat)


if __name__ == "__main__":
    main()
