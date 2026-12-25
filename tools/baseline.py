# tools/baseline.py
"""
Baseline builder: freeze the contract-only mortgage schedule per property.

Finance-readable summary
------------------------
A "baseline" is the clean, contract-only version of a mortgage: the schedule you
would get with no voluntary overpayments, no one-off lump sums, and no bank
habit of folding a standing extra into the monthly payment. It is the reference
the golden-master test locks, so later refactors can be proven not to move a
single cent. This tool builds that baseline for each enabled property in a
portfolio (or for one property on its own) and writes the frozen CSVs plus a
KPI sheet.

Technical summary
-----------------
``main()`` accepts ``--portfolio`` (every enabled mortgage property) or
``--inputs``/``--actuals`` (one property). ``_run_single`` optionally sanitises
the overlays out of the config, persists the effective inputs beside the
outputs for audit, runs the engine and writes the frozen CSVs plus the KPI
workbook. A valuation-only property is skipped: it has no loan to baseline.

Lender-profile note: the effective inputs are written under the output folder
for audit and then reloaded from there. The loader is pointed at the original
data tree's lenders folder explicitly, so a baseline run honours the same
lender profile as a normal run: the overpayment-cap allowance is populated and
projected payment dates use the Modified Following convention. Before this the
baseline looked for a lenders folder beside the output folder, found none, and
silently fell back to day clamping with no cap. The affected golden fixtures
were re-baselined in the same change (see tools/rebaseline_golden.py).
"""
from __future__ import annotations
from pathlib import Path
import argparse
import copy
import sys
import yaml
import pandas as pd

from src.engine import load_inputs, load_actuals, run_engine
from src.engine.helpers import slugify
# The canonical "no mortgage" test lives with the kind taxonomy, so the engine,
# the tools and the test harness cannot drift apart on what it means.
from src.engine.kinds import is_valuation_only_entry
from src.metrics import compute_baseline_kpis
# Path resolver: output root and per-property paths come from the config
# layer instead of being assumed relative to the current working directory.
from src.paths import (
    BASELINE_DIRNAME,
    PORTFOLIO_OUT_DIRNAME,
    resolve_data_dir,
    resolve_out_dir,
    resolve_relative,
)


# ---------------- utilities ----------------

def _slug(name: str) -> str:
    """Turn a property name into a filesystem-safe output folder slug.

    Finance note: the slug is the per-property subfolder name (for example
    'Property A' -> 'property-a'), so each property's frozen baseline lands in
    its own predictable place. Delegates to the canonical helpers.slugify so the
    baseline folder and the engine's workbook slug can never drift apart.
    """
    return slugify(name)


def _read_yaml(p: Path) -> dict:
    """Read a YAML file into a plain dict."""
    return yaml.safe_load(p.read_text(encoding="utf-8"))


def _write_yaml(p: Path, data: dict) -> None:
    """Write a dict back to YAML, keeping key order for a readable diff."""
    p.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _is_valuation_only(p: dict) -> bool:
    """Return True when a portfolio entry has no mortgage to baseline.

    Finance note: a baseline is the contract-only mortgage schedule. An
    owned-outright property has no loan, so it declares no `actuals` file and
    there is nothing to freeze. Delegates to the canonical
    ``kinds.is_valuation_only_entry`` so every caller agrees.
    """
    return is_valuation_only_entry(p)


def _friendly_stop(name: str, exc: Exception) -> None:
    """Print a plain-English failure line for one property and stop cleanly."""
    print(f"[baseline] '{name}' could not be built: {exc}", file=sys.stderr)
    print(
        "[baseline] run  python -m mortflow check  to list what to fix, then run again.",
        file=sys.stderr,
    )
    raise SystemExit(1)


def _sanitize_for_strict_baseline(cfg: dict) -> dict:
    """
    Return a deep-copied inputs dict with every voluntary-overpayment overlay
    removed, so the run produces the contract-only baseline.

    The recurring standing overpayment lives on each contract's
    ``standing_overpayment`` window (``loan.contracts[].standing_overpayment``)
    in the contracts schema, and in the top-level ``overpay_rules`` in the legacy
    one. A strict baseline strips both, or the +EUR200/month extra would leak
    into the "no overpayments" reference.

    What it removes:
    - Each contract's ``standing_overpayment`` (the new-schema recurring extra).
    - The one-off ``lump_sums`` overlay.
    - The legacy top-level ``overpay_rules`` (still used by un-migrated files),
      and forces ``bank.merge_standing_extra_into_payment`` off, so a strict
      baseline of a still-legacy property stays contract-only too.

    It leaves contractual holidays, rate blocks, and the contracts' agreed
    instalments and rates intact: those are the contract, not an overlay.
    """
    c = copy.deepcopy(cfg)

    # New-schema recurring extra: strip each contract's standing_overpayment.
    # The extra rides inside loan.contracts[].standing_overpayment, so removing
    # the top-level overpay_rules alone would not clear it.
    loan = c.get("loan")
    if isinstance(loan, dict):
        for contract in (loan.get("contracts") or []):
            if isinstance(contract, dict):
                contract.pop("standing_overpayment", None)

    # One-off lump sums: removed in both schemas.
    c["lump_sums"] = []

    # Legacy overlays: still honoured for un-migrated files so their strict
    # baseline is unchanged. overpay_rules is the pre-contracts recurring extra;
    # merging extras into the base payment is forced off for baseline clarity.
    c["overpay_rules"] = []
    bank = c.get("bank") or {}
    bank["merge_standing_extra_into_payment"] = False
    c["bank"] = bank

    return c


_LEGACY_BASELINE_FILES = (
    "baseline_kpis.xlsx",
    "baseline.effective.inputs.yaml",
    "csv/baseline_monthly.csv",
    "csv/baseline_reconcile.csv",
    "csv/baseline_events_daily.csv",
)


def _remove_legacy_baseline(prop_dir: Path) -> None:
    """Delete baseline files an older version wrote beside the model workbook."""
    for rel in _LEGACY_BASELINE_FILES:
        target = prop_dir / rel
        if target.is_file():
            target.unlink()


def _write_outputs(out_dir: Path, monthly, reconcile, events, csv_subdir: str) -> None:
    """Write the three frozen baseline CSVs into this baseline folder's csv/ sub-folder.

    ``out_dir`` is the property's ``baseline/`` folder (or a test's own output
    folder). The frozen CSVs land under ``csv_subdir`` (default "csv"), so the
    baseline folder shows baseline_kpis.xlsx and the effective-inputs YAML at its
    root and the frozen CSVs under csv/. An empty csv_subdir keeps them at the
    root. CSV contents are unchanged, so the golden master stays green.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    # The frozen CSVs go under csv_subdir; an empty value keeps them at out_dir.
    csv_dir = (out_dir / csv_subdir) if csv_subdir else out_dir
    csv_dir.mkdir(parents=True, exist_ok=True)
    monthly.to_csv(csv_dir / "baseline_monthly.csv", index=False)
    reconcile.to_csv(csv_dir / "baseline_reconcile.csv", index=False)
    events.to_csv(csv_dir / "baseline_events_daily.csv", index=False)


def _run_single(inputs_path: Path, actuals_path: Path, out_dir: Path, *, strict_baseline: bool) -> dict:
    """
    Load inputs, optionally sanitise to strict baseline, run engine, write artefacts,
    compute baseline KPI dict (values-only).
    """
    raw = _read_yaml(inputs_path)
    effective = _sanitize_for_strict_baseline(raw) if strict_baseline else raw

    # Persist the *effective* inputs to make runs reproducible/auditable.
    eff_path = out_dir / "baseline.effective.inputs.yaml"
    out_dir.mkdir(parents=True, exist_ok=True)
    _write_yaml(eff_path, effective)

    # Run with the effective config (not the raw). The effective config is
    # written under the output folder for audit, so the loader cannot find the
    # lenders folder from there; point it at the original data tree instead, or
    # the baseline silently loses the overpayment cap and the payment-date
    # convention that the normal run honours.
    lenders_dir = Path(inputs_path).resolve().parent.parent / "lenders"
    inputs = load_inputs(eff_path, lenders_dir=lenders_dir)
    actuals = load_actuals(actuals_path)
    monthly, reconcile, events = run_engine(inputs, actuals)

    # Route the frozen CSVs into this baseline folder's csv/ sub-folder
    # (the knob the schema parsed onto inputs.output). The KPI workbook and the
    # effective-inputs YAML stay at the baseline folder's root.
    _write_outputs(out_dir, monthly, reconcile, events, inputs.output.csv_subdir)

    # KPIs (BC: pass inputs/monthly/events for richer fields, e.g. as_of_date)
    k = compute_baseline_kpis(inputs, monthly, events)
    # Write a compact XLSX row for humans
    pd.DataFrame([k]).to_excel(out_dir / "baseline_kpis.xlsx", index=False)
    return k


def _load_portfolio(path: Path) -> list[dict]:
    raw = _read_yaml(path)
    props = raw.get("properties") or []
    if not isinstance(props, list):
        raise ValueError("portfolio.yaml must contain a 'properties' list")
    # keep only enabled properties
    return [p for p in props if p.get("enabled", True)]


# ---------------- CLI entry ----------------

def main(argv=None):
    ap = argparse.ArgumentParser(description="S0 Baseline builder(s)")
    g = ap.add_mutually_exclusive_group(required=False)
    g.add_argument(
        "--portfolio",
        type=Path,
        help="Path to portfolio.yaml (default: portfolio.yaml in the configured data folder)",
    )
    g.add_argument("--inputs", type=Path, help="Single property: inputs.yaml")
    ap.add_argument("--actuals", type=Path, help="Single property: actuals.csv (required with --inputs)")
    # --out is optional now.  When omitted, the output root is resolved through
    # the config layer (CLI > MORTGAGE_OUT_DIR > paths.local.yaml > <repo>/out).
    ap.add_argument("--out", type=Path, default=None, help="Root output folder (overrides config)")
    ap.add_argument("--strict-baseline", action="store_true",
                    help="Sanitise overlays (overpay/lumps/merge) for contract-only baseline")
    args = ap.parse_args(argv)

    # With neither --portfolio nor --inputs, default to the configured data
    # folder's portfolio.yaml (same default as tools.pipeline and the unified
    # `python -m mortflow baseline`), so the common case needs no path argument.
    if args.portfolio is None and args.inputs is None:
        args.portfolio = resolve_data_dir() / "portfolio.yaml"
        if not args.portfolio.is_file():
            ap.error(f"portfolio file not found: {args.portfolio}")

    # Resolve the output root through the config layer.  Passing the raw CLI value
    # (or None) keeps an explicit --out as the highest-priority source.
    out_root = resolve_out_dir(str(args.out) if args.out is not None else None)
    out_root.mkdir(parents=True, exist_ok=True)

    if args.portfolio:
        rows = []
        for p in _load_portfolio(args.portfolio):
            name = p.get("name", "property")
            kind = p.get("property_kind", "")
            # A no-mortgage property has no actuals and no
            # contractual schedule to freeze. Skip it here (the engine's
            # valuation-only path and tools/portfolio.py handle it) rather than
            # raising KeyError on the missing actuals path.
            if _is_valuation_only(p):
                print(
                    f"[baseline] Skipping {name} ({kind or 'no kind'}): "
                    "valuation-only, no mortgage baseline.",
                    file=sys.stderr,
                )
                continue
            # Resolve per-property paths relative to the portfolio.yaml location so
            # relative entries do not depend on the current working directory.
            in_path = resolve_relative(args.portfolio, p["inputs"])
            ac_path = resolve_relative(args.portfolio, p["actuals"])
            prop_dir = out_root / _slug(p.get("out_dir", name))
            # The frozen baseline lives in its own baseline/ folder beside the
            # model workbook, so the property folder shows model outputs and
            # the baseline separately.
            out_dir = prop_dir / BASELINE_DIRNAME
            # Plain ASCII arrow: a Windows console on the legacy code page
            # (cp1252) cannot encode a non-ASCII character and the print would
            # crash the run with UnicodeEncodeError.
            print(f"[baseline] Building {'STRICT ' if args.strict_baseline else ''}baseline -> {name} ({kind})")
            try:
                k = _run_single(in_path, ac_path, out_dir, strict_baseline=args.strict_baseline)
            except (ValueError, FileNotFoundError) as exc:
                _friendly_stop(name, exc)
            _remove_legacy_baseline(prop_dir)
            rows.append({"property_name": name, "property_kind": kind} | k)

        # Portfolio-level sheet for quick comparison, with the other
        # portfolio-wide reports under portfolio/.
        portfolio_dir = out_root / PORTFOLIO_OUT_DIRNAME
        portfolio_dir.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(rows).to_excel(portfolio_dir / "portfolio_baseline_kpis.xlsx", index=False)
        legacy_portfolio = out_root / "portfolio_baseline_kpis.xlsx"
        if legacy_portfolio.is_file():
            legacy_portfolio.unlink()
        print(f"Wrote portfolio baselines to: {out_root}")
        return

    # Single property mode
    if not args.inputs or not args.actuals:
        ap.error("--inputs and --actuals are both required when not using --portfolio")

    out_dir = out_root / _slug(args.inputs.parent.name) / BASELINE_DIRNAME
    # Plain ASCII arrow: see the comment on the batch-mode line above.
    print(f"[baseline] Building {'STRICT ' if args.strict_baseline else ''}baseline (single) -> {out_dir}")
    try:
        _run_single(args.inputs, args.actuals, out_dir, strict_baseline=args.strict_baseline)
    except (ValueError, FileNotFoundError) as exc:
        _friendly_stop(str(args.inputs), exc)
    print(f"Wrote outputs to: {out_dir}")


if __name__ == "__main__":
    main()
