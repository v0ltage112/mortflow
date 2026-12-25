# tools/result_brief.py
"""Plain-English recap of what a run just rebuilt (for the CLI and run.bat).

Finance-readable summary
------------------------
After a successful run this prints one line per property: the date its figures
are as of, what is still owed and the monthly payment (or the value for an
owned-outright property), plus the time the summary files were written. It
reads only ``portfolio_summary.csv`` and the files on disk; it calculates
nothing.

Technical summary
-----------------
``brief_lines(out_root)`` returns plain text lines (empty when no run outputs
exist so a dry run stays quiet); ``python -m tools.result_brief`` prints them
for the configured output folder.
"""
from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path
from typing import List, Optional


def _money(value: Optional[str]) -> str:
    """Format a numeric cell with thousands separators and 2dp, or empty text."""
    try:
        return f"{float(value):,.2f}"
    except (TypeError, ValueError):
        return ""


def _written_at(out_root: Path) -> Optional[str]:
    """Return the local write time of the summary files, or None."""
    candidates = [
        out_root / "start_here.html",
        out_root / "portfolio" / "csv" / "portfolio_summary.csv",
    ]
    stamps = [p.stat().st_mtime for p in candidates if p.is_file()]
    if not stamps:
        return None
    return datetime.fromtimestamp(max(stamps)).strftime("%d %b %Y %H:%M")


def brief_lines(out_root: Path) -> List[str]:
    """Return the plain-English recap lines, or [] when no run outputs exist."""
    out_root = Path(out_root)
    summary = out_root / "portfolio" / "csv" / "portfolio_summary.csv"
    if not summary.is_file():
        return []
    with summary.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    when = _written_at(out_root)
    header = "Everything was rebuilt from your latest data"
    if when:
        header += f" (files written {when})"
    lines = [header + ":"]
    for row in rows:
        name = row.get("property_name") or "?"
        kind = row.get("property_kind") or ""
        currency = row.get("currency") or ""
        as_of = row.get("as_of_date") or ""
        if kind == "owned_outright":
            lines.append(
                f"  {name}: worth {currency} {_money(row.get('native_value'))} (as of {as_of})"
            )
            continue
        detail = (
            f"owes {currency} {_money(row.get('current_balance'))}, "
            f"payment {currency} {_money(row.get('contractual_payment'))}"
        )
        extra = _money(row.get("current_overpayment"))
        if extra and extra != "0.00":
            detail += f" + {currency} {extra} extra"
        lines.append(f"  {name}: {detail} (as of {as_of})")
    return lines


def main() -> int:
    """Print the recap for the configured output folder."""
    from src.paths import resolve_out_dir

    lines = brief_lines(resolve_out_dir())
    if not lines:
        print("[result_brief] no run outputs yet; run mortflow first")
        return 1
    for line in lines:
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
