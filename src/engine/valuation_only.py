# src/engine/valuation_only.py
"""Valuation-only run path for properties with no mortgage.

Finance-readable summary
------------------------
Some properties in the portfolio carry no mortgage at all (a fully owned
apartment, for example). For those there is no loan schedule, no bank
reconciliation, and no rental-tax computation to run. The only thing the model
tracks is what the property is worth over time. This module is that path: it
takes the property's base value, growth assumption, and a base date, and walks
the value forward month by month to the modelling horizon, then writes a small
value-over-time output (a CSV and a formatted workbook). There is no
loan-to-value figure here because there is no loan.

Technical summary
-----------------
Pure, side-effect-free build plus a thin writer. ``_read_valuation_anchor``
collects the minimal value inputs from a dedicated top-level ``valuation:``
block (with a fall back to any loan-derived fields already on ``Inputs``).
``build_valuation_schedule`` walks ``monthly.month_span`` and values each month
through the shared ``valuation.property_value_on`` so the growth/revaluation
maths has exactly one definition across the package. ``write_valuation_outputs``
saves ``valuation_schedule.csv`` and a formatted ``<slug>_model.xlsx`` via the
shared ``report`` helpers. ``run_valuation_only`` orchestrates the three.

Phase 6 / S3 note: new module. The CLI (``src/engine/__main__.py``) branches to
``run_valuation_only`` when ``meta.mortgage_enabled`` is False, so a no-mortgage
property runs end to end instead of crashing in the loan engine. Mortgage-
bearing properties never enter this path and are byte-for-byte unchanged.

Phase 6 / S4 note: the writer now honours the parsed ``output`` block. ``write_csv``
gates ``valuation_schedule.csv``; ``write_excel`` gates the workbook; ``currency``
selects the money mask via ``report.money_number_format``. ``include_daily_events``
does not apply because there is no daily event log on this path. Every default is
on with euro formatting, so a default valuation-only run is identical to S3.

Phase 8 / S2 note: the workbook is renamed to ``<slug>_model.xlsx`` (the slug
from ``helpers.slugify``, the same one the output folder uses) instead of the
generic ``valuation_outputs.xlsx``, and the Summary sheet is moved to the front
so it leads the Valuation sheet. These are file-name and tab-order changes only;
the value-over-time figures are unchanged.

Phase 8 / S3 note: the value-over-time CSV (``valuation_schedule.csv``) is now
written into the ``output.csv_subdir`` sub-folder (default ``csv``) rather than
beside the workbook, matching the mortgage path. The workbook stays at the
property root; an empty ``csv_subdir`` restores the flat layout. The figures are
unchanged.

Phase 11 / S2 note: an optional ``cost_basis_value`` (and ``cost_basis_note``) on
the ``valuation`` block records what the property actually cost to acquire,
purely as a reference figure. It is never read by ``property_value_on``, so a
config that omits it produces byte-identical ``property_value`` figures to
before. When present, it is repeated on every row of ``valuation_schedule.csv``
as ``cost_basis_value`` and ``unrecoverable_acquisition_cost`` (cost basis minus
the modelled base value), and the same two figures land on the workbook Summary
sheet, so a reader of only the outputs never loses the acquisition-cost gap a
net-realisable-value valuation basis does not recover.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import List, Optional

import pandas as pd
import yaml
from openpyxl.styles import Font

from .helpers import ensure_date, growth_to_decimal, slugify
from .schema import Inputs, ValuationBlock
from .valuation import effective_value_blocks, property_value_on
from .monthly import month_span
# Phase 6 / S4: money_number_format turns the output.currency knob into the Excel
# money mask; it defaults to the original euro mask for EUR.
from .report import _add_table, _format_sheet, money_number_format

@dataclass
class _ValuationAnchor:
    """The minimal value inputs ``property_value_on`` needs, for a no-loan property.

    Finance note: an owned-outright property has no ``loan`` block, so the price,
    growth rate, and the date the value is anchored from come from a dedicated
    ``valuation`` block instead. This small object carries exactly those fields
    under the same attribute names the shared valuation helper reads, so the
    value-over-time maths is identical to a mortgaged property's LTV path.

    Phase 11 / S2: two reference-only fields, ``cost_basis_value`` and
    ``cost_basis_note``, carry what the property actually cost to acquire.
    ``property_value_on`` never reads them; they exist purely so the schedule
    and workbook can surface the acquisition-cost gap without touching the
    growth maths.
    """

    # Attribute names deliberately mirror ``Inputs`` so ``property_value_on`` can
    # consume this object unchanged (it only reads these four attributes).
    property_price: float            # base value the growth path starts from
    property_growth_pa: float        # annual growth (decimal or whole percent)
    drawdown_date: date              # reused as the base-valuation date
    valuation_blocks: List[ValuationBlock] = field(default_factory=list)
    # Phase 11 / S2: reference-only acquisition-cost figures (see module note).
    cost_basis_value: Optional[float] = None   # total invested, in the property's own currency
    cost_basis_note: str = ""                  # free-text provenance, e.g. "transfer ledger total"

def _read_valuation_anchor(inputs: Inputs, raw_cfg: dict) -> _ValuationAnchor:
    """Collect the base value, growth, base date, and any revaluation blocks.

    Finance note: reads the dedicated ``valuation`` block an owned-outright
    config carries (base value, growth, the date the value is anchored from, and
    optional later revaluations). If that block is absent it falls back to any
    loan-derived value already on ``Inputs`` so a mortgaged config could in
    principle reuse the same path. It fails loudly when there is no positive base
    value or no base date, because then there is nothing meaningful to grow.

    Phase 11 / S2: also reads the optional ``cost_basis_value`` /
    ``cost_basis_note`` reference figures. Absent by default, so an existing
    config without them resolves an anchor identical to before.
    """
    val = (raw_cfg.get("valuation") or {})

    # Base value: dedicated block first ('base_value' or 'value'), then any
    # loan-derived price the schema already parsed onto Inputs.
    base_value = val.get("base_value", val.get("value"))
    if base_value is None:
        base_value = inputs.property_price
    base_value = float(base_value or 0.0)

    # Base date: dedicated block first ('base_date' or 'start'), then the loan
    # drawdown date if a loan block happened to be present.
    base_date_raw = val.get("base_date", val.get("start"))
    if base_date_raw is not None:
        base_date = ensure_date(base_date_raw)
    elif inputs.drawdown_date is not None:
        base_date = inputs.drawdown_date
    else:
        base_date = None

    # Growth: dedicated block first, then the loan-derived growth on Inputs.
    # property_value_on normalises this through growth_to_decimal itself, so the
    # raw user value (0.03 or 3) is passed straight through here.
    growth_raw = val.get("growth_pa", inputs.property_growth_pa)

    # Optional revaluation blocks, normalised exactly like schema.load_inputs so
    # a value/growth regime change behaves the same whether the property has a
    # loan or not.
    blocks_raw = (val.get("blocks") or val.get("valuation_blocks") or [])
    blocks: List[ValuationBlock] = []
    for vb in blocks_raw:
        blocks.append(
            ValuationBlock(
                start=ensure_date(vb["start"]),
                base_value=float(vb["value"]),
                growth_pa=growth_to_decimal(vb.get("growth_pa", growth_raw)),
            )
        )
    # Inherit any blocks the schema already parsed from a loan block, if present.
    if inputs.valuation_blocks:
        blocks.extend(inputs.valuation_blocks)
    blocks = sorted(blocks, key=lambda b: b.start)

    # Nothing to grow without a positive base value and a base date: fail loud
    # rather than silently emitting a flat or empty series.
    if base_value <= 0.0 or base_date is None:
        raise ValueError(
            "valuation-only run needs a positive base value and a base date; "
            "add a 'valuation' block with base_value and base_date (or a loan "
            "block carrying property_price and drawdown_date)"
        )

    # Phase 11 / S2: the acquisition-cost reference figures. A missing key stays
    # None, so build_valuation_schedule and write_valuation_outputs both skip
    # emitting anything for it, reproducing the pre-S2 output exactly.
    cost_basis_raw = val.get("cost_basis_value")
    cost_basis_value = (None if cost_basis_raw is None else float(cost_basis_raw))
    cost_basis_note = str(val.get("cost_basis_note", "") or "")

    return _ValuationAnchor(
        property_price=base_value,
        property_growth_pa=growth_raw,
        drawdown_date=base_date,
        valuation_blocks=blocks,
        cost_basis_value=cost_basis_value,
        cost_basis_note=cost_basis_note,
    )

def build_valuation_schedule(inputs: Inputs, anchor: _ValuationAnchor) -> pd.DataFrame:
    """Return a month-by-month property value series to the modelling horizon.

    Finance note: this is the whole deliverable for a no-mortgage property: one
    row per calendar month from the base-valuation date to the modelling end
    date, each showing the modelled property value that month. There is no
    balance and no LTV because there is no loan.

    Phase 11 / S2: when the anchor carries a ``cost_basis_value``, every row also
    repeats it alongside ``unrecoverable_acquisition_cost`` (cost basis minus the
    modelled base value). Both are constants, not a series: the money actually
    spent on acquisition does not change month to month, so repeating it on every
    row (rather than only the first) means a reader of any single row, or a
    filtered slice of the CSV, still sees the figure. When no cost basis is
    configured neither column is added, so the schedule shape is byte-identical
    to before.
    """
    end = inputs.modelling_end_date
    if end is None:
        # Without a horizon there is no end to the value series; the contractual
        # term fallback used for loans does not exist for an owned-outright file.
        raise ValueError(
            "valuation-only run needs a modelling horizon; add modelling.end_date"
        )

    # One first-of-month entry from the base date to the horizon (shared helper).
    months = month_span(anchor.drawdown_date, end)

    # Phase 11 / S2: pre-compute the two constant reference figures once, outside
    # the loop, since they never vary by month.
    has_cost_basis = anchor.cost_basis_value is not None
    cost_basis_value = round(float(anchor.cost_basis_value), 2) if has_cost_basis else None
    unrecoverable_cost = (
        round(float(anchor.cost_basis_value) - float(anchor.property_price), 2)
        if has_cost_basis
        else None
    )

    # The value curve is built once and reused for every month in the series.
    value_blocks = effective_value_blocks(anchor)

    rows = []
    for ms in months:
        row = dict(
            month_start=ms,
            ym=ms.year * 100 + ms.month,
            # Reuse the shared valuation maths; the anchor duck-types as Inputs.
            property_value=round(property_value_on(anchor, ms, value_blocks), 2),
        )
        # Phase 11 / S2: additive columns, only present when a cost basis is
        # configured, so a config without one keeps the original three columns.
        if has_cost_basis:
            row["cost_basis_value"] = cost_basis_value
            row["unrecoverable_acquisition_cost"] = unrecoverable_cost
        rows.append(row)
    return pd.DataFrame(rows)

def write_valuation_outputs(
    out_dir: Path, schedule: pd.DataFrame, inputs: Inputs, anchor: _ValuationAnchor
) -> None:
    """Write the valuation-only CSV and a formatted XLSX workbook.

    Finance note: saves the value-over-time table as a plain CSV (for machines
    and fixtures) and as a readable Excel workbook with a one-look Summary sheet
    (base value, growth, horizon value) followed by the Valuation sheet.
    Formatting and file naming only; no figure is changed here.

    Phase 6 / S4: the ``output`` block gates the two artefacts and selects the
    money mask. Defaults are on with euro formatting, so a default run is
    identical to S3. ``include_daily_events`` is not consulted because this path
    has no daily event log.

    Phase 8 / S2: the workbook is named ``<slug>_model.xlsx`` (same slug as the
    output folder) and the Summary sheet leads the Valuation sheet.

    Phase 8 / S3: the CSV is demoted into the ``output.csv_subdir`` sub-folder
    (default ``csv``); the workbook stays at the property root.

    Phase 11 / S2: when the anchor carries a ``cost_basis_value``, the Summary
    sheet gains two extra rows, "Cost basis (invested)" and "Unrecoverable
    acquisition cost", both money-formatted in the property's own currency. This
    is the same figure now repeated on every schedule row; the Summary sheet
    gives a one-look version of it. Absent a cost basis, the Summary sheet is
    unchanged from before.
    """
    # Phase 6 / S4: honour the output knobs. write_csv and write_excel gate the
    # two artefacts; currency selects the money symbol used in the workbook.
    out_cfg = inputs.output
    money_fmt = money_number_format(out_cfg.currency)

    # Phase 8 / S2: name the workbook from the property slug, the same slug the
    # output folder uses (via helpers.slugify), so a valuation-only property
    # produces <slug>_model.xlsx (for example property-c_model.xlsx) instead of a
    # generic valuation_outputs.xlsx. Fall back to the folder name, then
    # "property", if a config somehow carries no meta name.
    meta_name = inputs.meta.name if (inputs.meta and inputs.meta.name) else None
    slug = slugify(meta_name) if meta_name else (slugify(out_dir.name) or "property")
    workbook_name = f"{slug}_model.xlsx"

    # CSV first: machine-readable and friendly to a future locked fixture.
    # Phase 8 / S3: the valuation CSV is demoted into out_cfg.csv_subdir
    # (default "csv"), matching the mortgage path, so an owned-outright folder
    # also shows <slug>_model.xlsx + a tidy csv/ folder. An empty csv_subdir
    # keeps the old flat layout.
    if out_cfg.write_csv:
        csv_dir = (out_dir / out_cfg.csv_subdir) if out_cfg.csv_subdir else out_dir
        csv_dir.mkdir(parents=True, exist_ok=True)
        schedule.to_csv(csv_dir / "valuation_schedule.csv", index=False)

    if out_cfg.write_excel:
        with pd.ExcelWriter(out_dir / workbook_name, engine="openpyxl") as xl:
            schedule.to_excel(xl, sheet_name="Valuation", index=False)
            wb = xl.book
            ws_v = xl.sheets["Valuation"]

            # Table + number formats reuse the shared report helpers for one look.
            # Phase 11 / S2: money_cols grows by two when the schedule carries the
            # cost-basis columns, so those columns get the same money mask.
            money_cols = ["property_value"]
            if "cost_basis_value" in schedule.columns:
                money_cols += ["cost_basis_value", "unrecoverable_acquisition_cost"]
            _add_table(ws_v, "Valuation")
            _format_sheet(
                ws_v,
                money_cols=money_cols,
                date_cols=["month_start"],
                money_format=money_fmt,
            )

            # ---------------- Summary (values only) ----------------
            ws_s = wb.create_sheet("Summary")
            ws_s.append(["Metric", "Value"])

            first_value = float(schedule.iloc[0]["property_value"]) if not schedule.empty else None
            last_value = float(schedule.iloc[-1]["property_value"]) if not schedule.empty else None

            rows = [
                ("Property", inputs.meta.name if inputs.meta else ""),
                ("Property kind", inputs.meta.kind if inputs.meta else ""),
                ("Base valuation date", anchor.drawdown_date),
                ("Base value", float(anchor.property_price)),
                ("Annual growth", growth_to_decimal(anchor.property_growth_pa)),
                ("Modelling end date", inputs.modelling_end_date),
                ("Value at base date", first_value),
                ("Value at horizon", last_value),
                ("Months modelled", int(len(schedule))),
                ("LTV", "n/a (no mortgage)"),
            ]
            # Phase 11 / S2: the two acquisition-cost rows land right after "Base
            # value" so a reader sees the modelled basis and the real cost
            # together, before the horizon figures. Only added when configured.
            if anchor.cost_basis_value is not None:
                base_value_idx = next(i for i, (k, _v) in enumerate(rows) if k == "Base value")
                unrecoverable = float(anchor.cost_basis_value) - float(anchor.property_price)
                rows[base_value_idx + 1 : base_value_idx + 1] = [
                    ("Cost basis (invested)", float(anchor.cost_basis_value)),
                    ("Unrecoverable acquisition cost", unrecoverable),
                ]
            for k, v in rows:
                ws_s.append([k, v])

            ws_s.freeze_panes = "A2"
            ws_s["A1"].font = Font(bold=True)
            ws_s["B1"].font = Font(bold=True)
            # Phase 11 / S2: the two new rows are money-formatted the same as
            # Base value; their key names are added to money_keys only.
            money_keys = {
                "Base value", "Value at base date", "Value at horizon",
                "Cost basis (invested)", "Unrecoverable acquisition cost",
            }
            pct_keys = {"Annual growth"}
            date_keys = {"Base valuation date", "Modelling end date"}
            for r in range(2, ws_s.max_row + 1):
                k = ws_s.cell(row=r, column=1).value
                v = ws_s.cell(row=r, column=2)
                if k in money_keys:
                    # Currency-aware mask (euro by default) keeps a default run identical.
                    v.number_format = money_fmt
                if k in pct_keys:
                    v.number_format = "0.00%"
                if k in date_keys:
                    v.number_format = "yyyy-mm-dd"
            ws_s.column_dimensions["A"].width = 28
            ws_s.column_dimensions["B"].width = 28

            # Phase 8 / S2: Summary leads, Valuation follows. Cosmetic tab order
            # only; no value is touched.
            lead = ["Summary", "Valuation"]
            wb._sheets = [wb[t] for t in lead if t in wb.sheetnames] + [
                ws for ws in wb._sheets if ws.title not in lead
            ]

def run_valuation_only(
    inputs: Inputs, inputs_path: Path, out_dir: Path, raw_cfg: Optional[dict] = None
) -> pd.DataFrame:
    """Run the no-mortgage valuation-only path and write its outputs.

    Finance note: the single entry point the CLI calls for a no-mortgage
    property. It reads the value assumptions, builds the value-over-time series,
    and writes the CSV and workbook, then prints the same "Wrote outputs to:"
    line the mortgage path prints so any wrapper script behaves consistently.

    ``raw_cfg`` is the already-parsed inputs mapping when the caller has it
    (the CLI does, from its single strict read of the file); omitted, the file
    is read here so a direct call keeps working unchanged.
    """
    # Plain-English progress line for troubleshooting (stderr only; never stdout).
    print("[engine.valuation_only] starting valuation-only run", file=sys.stderr)

    out_dir.mkdir(parents=True, exist_ok=True)

    if raw_cfg is None:
        # Re-read the raw YAML for the dedicated valuation block: the schema
        # loader intentionally does not parse it (a no-mortgage file has no
        # loan block).
        raw_cfg = yaml.safe_load(Path(inputs_path).read_text(encoding="utf-8"))

    anchor = _read_valuation_anchor(inputs, raw_cfg)
    schedule = build_valuation_schedule(inputs, anchor)
    write_valuation_outputs(out_dir, schedule, inputs, anchor)

    print("Wrote outputs to:", out_dir.resolve())
    # Plain-English completion line for troubleshooting (stderr only).
    print("[engine.valuation_only] valuation-only run complete", file=sys.stderr)
    return schedule