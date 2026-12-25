# tools/new_property.py
"""Scaffold a new property folder and add it to portfolio.yaml.

Finance-readable summary
------------------------
This is the one command to add a property to your data folder. It creates the
folder, writes a starter inputs.yaml from the template for the property kind
(investment, primary or owned_outright), adds an empty actuals.csv for a
mortgage property, adds a private tenancy.local.yaml for a let, copies the
sample lender rulebook when none exists yet, and appends the entry to
portfolio.yaml. The starter file marks every value you must replace with a
``TODO`` comment; ``python -m tools.doctor`` then lists anything still missing.

Usage
-----
    python -m mortflow new-property --name "Flat 2" --kind investment
    python -m mortflow new-property --name "Home" --kind primary --folder home
    python -m tools.new_property --name "Apt" --kind owned_outright --data D:/data

Refuses to write into the bundled data_sample folder. With no --data flag it
uses the configured data folder (see docs/local_data.md).
"""
from __future__ import annotations

import argparse
import calendar
import sys
from datetime import date
from pathlib import Path
from typing import Dict, Optional, Sequence

# Make the repo root importable when run as `python tools/new_property.py`.
_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import yaml  # noqa: E402

from src.engine.helpers import slugify  # noqa: E402
from src.engine.kinds import _KIND_ALIASES  # noqa: E402
from src.paths import resolve_data_dir  # noqa: E402

_KINDS = ("investment", "primary", "owned_outright")
_TEMPLATE_DIR = _REPO_ROOT / "templates"
_SAMPLE_DATA_DIR = (_REPO_ROOT / "data_sample").resolve()
_SAMPLE_LENDER = _REPO_ROOT / "data_sample" / "lenders" / "sample_lender.yaml"


def _canonical_kind(raw: Optional[str]) -> str:
    """Normalise a kind spelling to a canonical kind, or '' when unknown."""
    if raw is None:
        return ""
    key = str(raw).strip().lower()
    if not key:
        return ""
    canonical = _KIND_ALIASES.get(key, "")
    return canonical if canonical in _KINDS else ""


def _add_months(start: date, months: int) -> date:
    """Return ``start`` shifted by ``months`` calendar months (day clamped)."""
    total = start.year * 12 + (start.month - 1) + months
    year, month_index = divmod(total, 12)
    month = month_index + 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _render_template(template_name: str, values: Dict[str, str]) -> str:
    """Read a template from templates/ and substitute every __TOKEN__."""
    text = (_TEMPLATE_DIR / template_name).read_text(encoding="utf-8")
    for token, value in values.items():
        text = text.replace(f"__{token}__", str(value))
    return text


def _portfolio_block(name: str, kind: str, folder: str) -> str:
    """Return the YAML list item for a new portfolio entry (2-space indent)."""
    has_actuals = kind != "owned_outright"
    tax_enabled = kind == "investment"
    lines = [
        f'  - name: "{name}"',
        f"    property_kind: {kind}",
        f"    inputs: {folder}/inputs.yaml",
    ]
    if has_actuals:
        lines.append(f"    actuals: {folder}/actuals.csv")
    lines += [
        "    enabled: true",
        f"    out_dir: {folder}",
        f"    tax_enabled: {'true' if tax_enabled else 'false'}",
    ]
    return "\n".join(lines) + "\n"


def _portfolio_names(portfolio_path: Path) -> list:
    """Return the property names already declared in portfolio.yaml (or [])."""
    if not portfolio_path.is_file():
        return []
    raw = yaml.safe_load(portfolio_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("properties"), list):
        return []
    return [str(p.get("name")) for p in raw["properties"] if isinstance(p, dict)]


def _register_in_portfolio(portfolio_path: Path, name: str, block: str) -> Optional[str]:
    """Append ``block`` to portfolio.yaml; return an error string on failure.

    Comments and formatting in an existing portfolio.yaml are preserved by
    appending text, then verifying the file still parses and carries the new
    entry; a failed verification restores the original file byte-for-byte.
    """
    if not portfolio_path.exists():
        portfolio_path.write_text(
            "portfolio_name: My Portfolio\nproperties:\n" + block, encoding="utf-8"
        )
        return None
    original = portfolio_path.read_text(encoding="utf-8")
    sep = "" if original.endswith("\n") else "\n"
    candidate = original + sep + block
    try:
        raw = yaml.safe_load(candidate)
        ok = (
            isinstance(raw, dict)
            and isinstance(raw.get("properties"), list)
            and any(
                isinstance(p, dict) and str(p.get("name")) == name
                for p in raw["properties"]
            )
        )
    except yaml.YAMLError:
        ok = False
    if not ok:
        portfolio_path.write_text(original, encoding="utf-8")
        return (
            "could not append the entry to portfolio.yaml safely (it may not end "
            "with a 'properties:' list); add the entry by hand"
        )
    portfolio_path.write_text(candidate, encoding="utf-8")
    return None


def scaffold(
    data_dir: Path,
    name: str,
    kind_raw: str,
    folder: Optional[str] = None,
    *,
    force: bool = False,
    today: Optional[date] = None,
) -> int:
    """Create the property folder, its starter files and its portfolio entry."""
    kind = _canonical_kind(kind_raw)
    if not kind:
        print(
            f"[new-property] unknown kind {kind_raw!r}; use one of {', '.join(_KINDS)}",
            file=sys.stderr,
        )
        return 2
    name = str(name or "").strip()
    if not name:
        print("[new-property] a property name is required", file=sys.stderr)
        return 2

    data_dir = Path(data_dir).expanduser().resolve()
    if data_dir == _SAMPLE_DATA_DIR:
        print(
            "[new-property] refusing to write into the bundled data_sample folder; "
            "point --data at your own data folder (or run tools.setup_local)",
            file=sys.stderr,
        )
        return 2

    slug = slugify(name)
    folder_name = str(folder or slug).strip().strip("/\\")
    if not folder_name or ".." in folder_name.replace("\\", "/").split("/"):
        print(f"[new-property] invalid folder name {folder!r}", file=sys.stderr)
        return 2

    prop_dir = data_dir / folder_name
    inputs_file = prop_dir / "inputs.yaml"
    portfolio_path = data_dir / "portfolio.yaml"
    if inputs_file.exists() and not force:
        print(
            f"[new-property] {inputs_file} already exists; pass --force to overwrite",
            file=sys.stderr,
        )
        return 1
    if name in _portfolio_names(portfolio_path) and not force:
        print(
            f"[new-property] portfolio.yaml already has an entry named {name!r}; "
            "pass --force to skip re-adding it",
            file=sys.stderr,
        )
        return 1

    start = today or date.today()
    term_months = 360
    values = {
        "PROPERTY_ID": slug,
        "NAME": name.replace('"', "'"),
        "LENDER": "sample_lender",
        "DRAWDOWN_DATE": start.isoformat(),
        "FIRST_PAYMENT_DATE": _add_months(start, 1).isoformat(),
        "TERM_MONTHS": str(term_months),
        "END_DATE": _add_months(start, term_months).isoformat(),
        "BASE_DATE": start.isoformat(),
        "AS_OF_DATE": start.isoformat(),
        "TENANCY_START": start.isoformat(),
        "RENT_DUE_DAY": str(start.day),
        "CURRENCY": "EUR",
    }

    prop_dir.mkdir(parents=True, exist_ok=True)
    inputs_file.write_text(
        _render_template(f"inputs.{kind}.template.yaml", values), encoding="utf-8"
    )
    made = [f"inputs:    {inputs_file}"]

    if kind != "owned_outright":
        actuals_file = prop_dir / "actuals.csv"
        actuals_file.write_text(
            (_TEMPLATE_DIR / "actuals.template.csv").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        made.append(f"actuals:   {actuals_file}  (header only - add your bank rows)")
    if kind == "investment":
        tenancy_file = prop_dir / "tenancy.local.yaml"
        tenancy_file.write_text(
            _render_template("tenancy.template.yaml", values), encoding="utf-8"
        )
        made.append(f"tenancy:   {tenancy_file}  (private; git-ignored)")

    # A lender profile is needed when the property has a loan: seed the sample
    # rulebook so the scaffold is loadable; real rules go in <lender>.local.yaml.
    lenders_dir = data_dir / "lenders"
    seeded_lender = lenders_dir / "sample_lender.yaml"
    if kind != "owned_outright" and not seeded_lender.exists() and _SAMPLE_LENDER.exists():
        lenders_dir.mkdir(parents=True, exist_ok=True)
        seeded_lender.write_text(
            _SAMPLE_LENDER.read_text(encoding="utf-8"), encoding="utf-8"
        )
        made.append(f"lender:    {seeded_lender}  (sample rulebook)")

    if force and name in _portfolio_names(portfolio_path):
        made.append(f"portfolio: {portfolio_path}  (entry '{name}' kept)")
    else:
        error = _register_in_portfolio(
            portfolio_path, name, _portfolio_block(name, kind, folder_name)
        )
        if error:
            print(f"[new-property] {error}", file=sys.stderr)
            return 1
        made.append(f"portfolio: {portfolio_path}  (entry '{name}' added)")

    print(f"[new-property] created {prop_dir}")
    for line in made:
        print(f"  {line}")
    print("Next:")
    print(f"  1. Edit {inputs_file} and replace the TODO placeholder values.")
    if kind != "owned_outright":
        print(f"  2. Fill {prop_dir / 'actuals.csv'} with your bank transactions.")
    print("  3. python -m mortflow check   (checks the new property)")
    print("  4. python -m mortflow run")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entry point: scaffold a property from flags or short prompts."""
    parser = argparse.ArgumentParser(
        description="Scaffold a new property folder and portfolio entry."
    )
    parser.add_argument("--name", help="Property display name (asked if omitted)")
    parser.add_argument(
        "--kind",
        help="investment, primary or owned_outright (asked if omitted; default investment)",
    )
    parser.add_argument(
        "--folder",
        default=None,
        help="Folder name under the data folder (default: slug of the name)",
    )
    parser.add_argument(
        "--data",
        type=Path,
        default=None,
        help="Data folder (default: the configured data folder)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing files / keep an existing portfolio entry",
    )
    args = parser.parse_args(argv)

    name = args.name
    if not name:
        name = input("Property name: ").strip()
        if not name:
            print("[new-property] no name given; nothing written", file=sys.stderr)
            return 1
    kind = args.kind
    if not kind:
        kind = (
            input("Property kind [investment/primary/owned_outright] (investment): ").strip()
            or "investment"
        )
    data_dir = args.data if args.data is not None else resolve_data_dir()
    return scaffold(data_dir, name, kind, args.folder, force=args.force)


if __name__ == "__main__":
    raise SystemExit(main())


