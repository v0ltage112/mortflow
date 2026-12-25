# mortflow/__main__.py
"""Unified mortflow command: ``python -m mortflow <command> [options]``.

Finance-readable summary
------------------------
One command for the whole product: set up the data location, check the inputs,
scaffold a new property, build baselines, or run everything. Each subcommand
forwards its options to the existing tool, so the plain ``python -m tools.<x>``
commands keep working exactly as before.

Usage
-----
    python -m mortflow --help
    python -m mortflow setup --data D:/data --out D:/out
    python -m mortflow check
    python -m mortflow new-property --name "Flat 2" --kind investment
    python -m mortflow baseline --strict-baseline
    python -m mortflow run
    python -m mortflow open
    python -m mortflow app
    python -m mortflow audit
"""
from __future__ import annotations

import importlib
import sys
from typing import Dict, Optional, Sequence, Tuple

# command -> (module providing main(argv), one-line description). Order is the
# order shown by --help: the day-to-day flow first, then the supporting tools.
_COMMANDS: Dict[str, Tuple[str, str]] = {
    "setup": ("tools.setup_local", "Point mortflow at your data and output folders"),
    "check": ("tools.doctor", "Check the configured data folder's inputs and wiring"),
    "new-property": ("tools.new_property", "Scaffold a new property folder and portfolio entry"),
    "workbook": ("tools.workbook", "Create or import the Excel input workbook (mortflow.xlsx)"),
    "baseline": ("tools.baseline", "Build contract-only baseline schedules"),
    "run": ("tools.pipeline", "Run the whole pipeline (baseline, portfolio, run record)"),
    "open": ("tools.open_results", "Open the latest results page (start_here.html)"),
    "app": ("tools.app", "Open the one-window app in your browser (this PC only)"),
    "audit": ("tools.audit_public", "Audit tracked files for private paths and identifiers"),
}


def _print_help() -> None:
    """Print the command list and a short usage line."""
    print("usage: python -m mortflow <command> [options]")
    print()
    print("commands:")
    for name, (_module, description) in _COMMANDS.items():
        print(f"  {name:<13} {description}")
    print()
    print("Add --help after a command for its own options "
          "(for example: python -m mortflow run --help).")


def _out_arg(args: Sequence[str]) -> Optional[str]:
    """Return the --out value passed after the command, if any."""
    tokens = list(args)
    for index, token in enumerate(tokens):
        if token == "--out" and index + 1 < len(tokens):
            return tokens[index + 1]
        if token.startswith("--out="):
            return token.split("=", 1)[1]
    return None


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Dispatch to the tool that implements ``argv[0]``."""
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help", "help"):
        _print_help()
        return 0

    command = args[0]
    if command not in _COMMANDS:
        print(f"[mortflow] unknown command {command!r}", file=sys.stderr)
        _print_help()
        return 2

    module_name, _description = _COMMANDS[command]
    module = importlib.import_module(module_name)
    try:
        result = module.main(args[1:])
    except (ValueError, FileNotFoundError, KeyError) as exc:
        # Friendly edge: a config problem should read as a sentence, not a
        # Python traceback, and point at the one command that lists the fixes.
        print(f"[mortflow] {command} could not finish: {exc}", file=sys.stderr)
        print("[mortflow] run  python -m mortflow check  to list what to fix.", file=sys.stderr)
        return 1
    # Tools return an exit code (or None); normalise so an exit code survives.
    code = int(result) if isinstance(result, int) else 0
    if command == "run" and code == 0:
        from src.paths import resolve_out_dir
        from tools.result_brief import brief_lines

        out_root = resolve_out_dir(_out_arg(args[1:]))
        lines = brief_lines(out_root)
        if lines:
            print(f"[mortflow] {lines[0]}")
            for line in lines[1:]:
                print(line)
        page = out_root / "start_here.html"
        if page.is_file():
            print(f"[mortflow] plain-English summary: {page}")
            print("[mortflow] open it with: python -m mortflow open")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
