# src/engine/cli.py
"""Command-line entry point for the mortgage engine package.

Finance-readable summary
------------------------
This is the runnable wrapper a person (or another script) uses to produce the
actual output files. It loads the config and the bank statement, runs the engine
once, works out the headline Summary figures, builds the optional Form 11 tax
tables, and writes the workbook and CSVs. It does no mortgage maths of its own;
it orchestrates the pieces. ``python -m src.engine`` runs ``main()`` here.

Technical summary
-----------------
``main()`` only: argument parsing, config resolution, the valuation-only branch
for a no-mortgage property, the engine call, and the two writer calls. The
Summary figures live in ``summary``, the workbook/CSV writing in ``writer``, and
the shared Excel shapes in ``report``. Console output (stdout and stderr) is
unchanged from the pre-split CLI.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .schema import load_actuals, load_inputs_with_raw
from .simulate import run_engine
from .summary import build_summary_rows, derive_summary_facts
from .valuation_only import run_valuation_only
from .writer import write_property_csvs, write_property_workbook

# Tax and path-resolver modules live one level up in ``src``.
from ..tax import load_tenancies, compute_tax_year_table
from ..paths import resolve_out_dir, resolve_relative


def main():
    """Entry point used by ``python -m src.engine``.

    Finance note: this is the button that produces the deliverables. It reads
    the configuration and bank statement, runs the model, assembles the Summary
    headline figures (as-of balance, YTD interest/principal, next payment, LTV),
    and writes the Excel workbook and CSVs that the business actually reviews.

    The CLI is intentionally lightweight: load configuration, run the engine,
    and write CSV/XLSX artefacts.  Any consumer that needs to re-use the logic
    should import :func:`run_engine` directly instead of shelling out.
    """
    # Plain-English progress line for troubleshooting (stderr only; the stdout
    # "Wrote outputs to:" line below stays byte-identical for the golden master).
    print("[engine.__main__] starting CLI run", file=sys.stderr)

    ap = argparse.ArgumentParser(description="Daily mortgage engine (ACT/365)")
    ap.add_argument("--inputs", type=Path, required=True, help="Path to inputs.yaml")
    # --actuals is optional at the parser level so a no-mortgage (valuation-only)
    # property can omit it. A mortgage-enabled property that omits it still
    # errors below, preserving the original contract for the loan path.
    ap.add_argument(
        "--actuals",
        type=Path,
        required=False,
        default=None,
        help="Path to actuals.csv (required for a mortgage property)",
    )
    # --out is optional now.  When omitted, the output folder is resolved through
    # the config layer (CLI > MORTGAGE_OUT_DIR > paths.local.yaml > <repo>/out).
    ap.add_argument("--out", type=Path, default=None, help="Output folder (overrides config)")
    args = ap.parse_args()

    # Resolve the output directory through the config layer.  Passing the raw CLI
    # value (or None) keeps an explicit --out as the highest-priority source.
    out_dir = resolve_out_dir(str(args.out) if args.out is not None else None)
    out_dir.mkdir(parents=True, exist_ok=True)

    # One strict parse of the config feeds both the parsed Inputs and the raw
    # mapping (portal snapshots, tax switches) used further down the run.
    inputs, raw_cfg = load_inputs_with_raw(args.inputs)

    # A no-mortgage property has no loan schedule, reconcile, or tax to run.
    # Branch to the valuation-only path, which writes a minimal value-over-time
    # output and returns. Mortgage-bearing properties skip this block entirely
    # and run exactly as before (the golden master path).
    meta = inputs.meta
    if meta is not None and not meta.mortgage_enabled:
        if not meta.valuation_enabled:
            # Mortgage off and valuation off means there is nothing to compute.
            ap.error("property has neither mortgage nor valuation enabled; nothing to run")
        run_valuation_only(inputs, args.inputs, out_dir, raw_cfg=raw_cfg)
        # Completion line mirrors the mortgage path for consistent troubleshooting.
        print("[engine.__main__] CLI run complete", file=sys.stderr)
        return

    # A mortgage-enabled property must have a bank-actuals CSV to reconcile
    # against; --actuals is optional at the parser level only so the valuation-
    # only path above can omit it.
    if args.actuals is None:
        ap.error("--actuals is required for a mortgage-enabled property")

    actuals = load_actuals(args.actuals)

    # Core engine run ---------------------------------------------------------
    monthly, reconcile, events = run_engine(inputs, actuals)

    # Summary headline facts, then the rows the Summary sheet shows. The rows
    # (and the portal-style metrics behind two of them) are only built when the
    # workbook is switched on, matching the pre-split CLI.
    facts = derive_summary_facts(inputs, monthly, reconcile, events, raw_cfg)
    summary_rows, summary_money_keys, summary_pct_keys, summary_date_keys = [], set(), set(), set()
    if inputs.output.write_excel:
        summary_rows, summary_money_keys, summary_pct_keys, summary_date_keys = build_summary_rows(
            inputs, monthly, events, facts
        )

    # ---- Tax (optional) ----
    tax_cfg = (raw_cfg.get("tax") or {})
    tax_enabled = bool(tax_cfg.get("enabled", False))

    tax_year_df = None
    ten_log_df = None
    tax_audit_df = None

    if tax_enabled:
        # Tax computations are optional and live in ``src.tax``.  They reuse the
        # monthly schedule produced earlier and therefore inherit the same
        # assumptions as the engine.
        pref = resolve_relative(args.inputs, tax_cfg.get("tenancy_file", "tenancy.local.yaml"))
        fb = resolve_relative(args.inputs, "tenancy.sample.yaml")
        tenancies, policy, _ = load_tenancies(pref, fb)
        tax_year_df, ten_log_df = compute_tax_year_table(monthly, raw_cfg, tenancies, policy)

        # monthly audit only when tax is enabled
        if (tax_cfg.get("audit") or {}).get("write_monthly", True):
            # Imported lazily because it is only needed when the monthly tax
            # audit is switched on; ..tax matches the top-of-file imports.
            from ..tax import compute_tax_monthly_audit
            tax_audit_df = compute_tax_monthly_audit(monthly, raw_cfg, tenancies, policy)

    # ---- Write outputs ----
    # Both writers honour the parsed ``output`` block: write_excel gates the
    # workbook, write_csv gates the CSVs, include_daily_events gates the events
    # sheet and events_daily.csv, currency selects the money mask, and
    # csv_subdir names the CSV sub-folder. Every default is on with euro
    # formatting, so an unchanged config writes the same files it always did.
    write_property_workbook(
        out_dir,
        inputs,
        monthly,
        reconcile,
        events,
        summary_rows=summary_rows,
        summary_money_keys=summary_money_keys,
        summary_pct_keys=summary_pct_keys,
        summary_date_keys=summary_date_keys,
        tax_year_df=tax_year_df,
        tenancy_log_df=ten_log_df,
        tax_audit_df=tax_audit_df,
    )
    write_property_csvs(
        out_dir,
        inputs,
        monthly,
        reconcile,
        events,
        tax_year_df=tax_year_df,
        tax_audit_df=tax_audit_df,
    )

    print("Wrote outputs to:", out_dir.resolve())
    # Plain-English completion line for troubleshooting (stderr only).
    print("[engine.__main__] CLI run complete", file=sys.stderr)


if __name__ == "__main__":
    main()

