# tools/setup_local.py
"""Point mortflow at your own data, check the wiring, or clear it.

Finance-readable summary
------------------------
This is the one command to run after cloning when you want to use your own
data instead of the bundled sample. Give it the folder that holds your
portfolio.yaml and the folder you want outputs written to. It checks the data
folder is usable, creates the output folder if needed, and writes the
git-ignored paths.local.yaml that the engine and the tools read. Nothing real
is ever written into a tracked file.

Usage
-----
    python -m tools.setup_local
        Ask for the two folders, then write paths.local.yaml.

    python -m tools.setup_local --data <dir> --out <dir>
        Same, without questions.

    python -m tools.setup_local --check
        Print where the data and output folders currently resolve from and
        whether the data folder holds a portfolio.yaml. Changes nothing.

    python -m tools.setup_local --reset
        Delete paths.local.yaml so the bundled sample data is used again.

See docs/local_data.md for the data folder layout and the privacy rules.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import yaml

# Make the repo root importable whether this runs as `python -m tools.setup_local`
# or as `python tools/setup_local.py`.
_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from src.paths import (  # noqa: E402
    local_paths_file,
    resolve_data_dir_with_source,
    resolve_out_dir_with_source,
)


# Header written above the two keys in paths.local.yaml. The file is
# git-ignored, so the paths it records never reach a tracked file.
_HEADER = (
    "# paths.local.yaml -- local data and output folders for this machine.\n"
    "#\n"
    "# Written by: python -m tools.setup_local\n"
    "# Git-ignored: this is where your real folder locations live, never in a\n"
    "# tracked file. Edit it by hand or re-run the setup tool.\n"
    "#\n"
    "# Precedence: a command-line flag, then the MORTGAGE_DATA_DIR and\n"
    "# MORTGAGE_OUT_DIR environment variables, then this file, then the in-repo\n"
    "# defaults. See docs/local_data.md.\n"
    "\n"
)


def _strip_quotes(text: str) -> str:
    """Trim whitespace and surrounding quotes copied into a prompt answer."""
    return text.strip().strip('"').strip("'").strip()


def _yaml_path(path: Path) -> str:
    """Return an absolute path with forward slashes, safe in YAML anywhere.

    Windows paths typed with backslashes would need escaping inside YAML, so
    the file always stores forward slashes; the resolver accepts either.
    """
    return path.expanduser().resolve().as_posix()


def validate_data_dir(data_dir: Path) -> List[str]:
    """Return the problems that stop ``data_dir`` being used as a data folder.

    A usable data folder exists and holds a ``portfolio.yaml``, the file that
    lists the properties to run. An empty list means the folder is usable.
    """
    problems: List[str] = []
    if not data_dir.exists():
        problems.append(f"data folder does not exist: {data_dir}")
        return problems
    if not data_dir.is_dir():
        problems.append(f"data path is a file, not a folder: {data_dir}")
        return problems
    if not (data_dir / "portfolio.yaml").is_file():
        problems.append(
            f"no portfolio.yaml in {data_dir}; point --data at the folder that "
            "contains portfolio.yaml (see docs/local_data.md)"
        )
    return problems


def count_enabled_properties(portfolio_path: Path) -> Optional[int]:
    """Return how many properties in portfolio.yaml are switched on, or None.

    Read-only and forgiving: a missing or malformed file returns None so the
    setup tool can report the situation without crashing.
    """
    try:
        raw = yaml.safe_load(Path(portfolio_path).read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(raw, dict):
        return None
    props = raw.get("properties")
    if not isinstance(props, list):
        return None
    return sum(1 for p in props if isinstance(p, dict) and p.get("enabled", False))


def write_local_paths(
    data_dir: Path, out_dir: Path, config_file: Optional[Path] = None
) -> Path:
    """Write ``paths.local.yaml`` linking this machine to ``data_dir`` / ``out_dir``.

    Any other keys an existing file already carries are kept, so a hand-added
    setting is not lost. Returns the path written.
    """
    target = Path(config_file) if config_file is not None else local_paths_file()
    existing: Dict[str, object] = {}
    if target.exists():
        try:
            loaded = yaml.safe_load(target.read_text(encoding="utf-8-sig"))
        except Exception:
            loaded = None
        if isinstance(loaded, dict):
            existing = dict(loaded)
    existing["data_dir"] = _yaml_path(data_dir)
    existing["out_dir"] = _yaml_path(out_dir)
    # The config sits at the repo root, which normally exists already; create
    # the parent anyway so the helper also works against a fresh folder.
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        _HEADER + yaml.safe_dump(existing, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    return target


def _plural(count: int, one: str, many: str) -> str:
    """Return ``one`` for a count of 1, else ``many``."""
    return one if count == 1 else many


def configuration_problems(data_dir: Path, out_dir: Path) -> List[str]:
    """Return the problems that stop the pair of folders being usable.

    The data folder must hold a portfolio.yaml. The output folder may not
    exist yet because it is created for you; it is only a problem when an
    existing path there is a file rather than a folder.
    """
    problems = validate_data_dir(data_dir)
    if out_dir.exists() and not out_dir.is_dir():
        problems.append(f"out path is a file, not a folder: {out_dir}")
    return problems


def configure(data_dir: Path, out_dir: Path) -> int:
    """Validate the folders, create the output folder, write paths.local.yaml.

    Returns 0 on success and 1 when the folders cannot be used.
    """
    data_dir = data_dir.expanduser().resolve()
    out_dir = out_dir.expanduser().resolve()

    problems = configuration_problems(data_dir, out_dir)
    if problems:
        print("Cannot use these folders:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1

    # The setup tool creates the output folder straight away so it is visible in
    # Explorer; the resolver would also recreate it on the next run if deleted.
    out_dir.mkdir(parents=True, exist_ok=True)
    target = write_local_paths(data_dir, out_dir)

    portfolio = data_dir / "portfolio.yaml"
    enabled = count_enabled_properties(portfolio)

    print(f"Wrote {target}")
    print(f"  data_dir: {_yaml_path(data_dir)}")
    print(f"  out_dir:  {_yaml_path(out_dir)}")
    if enabled is None:
        print("  portfolio.yaml: present, but could not be read as a properties list")
    else:
        print(f"  portfolio.yaml: {enabled} enabled {_plural(enabled, 'property', 'properties')}")
    print("Next: double-click run.bat (or run.bat menu), or use the tools directly:")
    print(f'  python -m tools.portfolio --portfolio "{portfolio}"')
    return 0


def cmd_check() -> int:
    """Print the resolved folders and where each came from. Changes nothing."""
    data_dir, data_source = resolve_data_dir_with_source()
    out_dir, out_source = resolve_out_dir_with_source()
    problems = validate_data_dir(data_dir)
    enabled = count_enabled_properties(data_dir / "portfolio.yaml")

    print("mortflow local data configuration")
    print(f"  data folder: {data_dir}")
    print(f"    from:      {data_source}")
    if not problems:
        if enabled is None:
            print("    portfolio.yaml: present, but could not be read as a properties list")
        else:
            print(
                f"    portfolio.yaml: {enabled} enabled "
                f"{_plural(enabled, 'property', 'properties')}"
            )
    print(f"  out folder:  {out_dir}")
    print(f"    from:      {out_source}")
    print(f"    exists:    {'yes' if out_dir.exists() else 'no (created on the first run)'}")
    for problem in problems:
        print(f"  problem:   {problem}", file=sys.stderr)
    return 1 if problems else 0


def cmd_reset() -> int:
    """Delete paths.local.yaml so the repo default data folder is used again."""
    target = local_paths_file()
    if not target.exists():
        print(f"No {target.name} at {target.parent}; nothing to reset.")
        return 0
    target.unlink()
    print(f"Removed {target}")
    print(
        "mortflow now uses the repo default: the git-ignored ./data folder when "
        "it holds a portfolio.yaml, otherwise the bundled ./data_sample folder."
    )
    return 0


def _prompt_folders() -> Tuple[Optional[Path], Optional[Path]]:
    """Ask for the data and output folders; (None, None) means nothing to do."""
    print("Point mortflow at your own data. Press Ctrl+C to cancel.")
    print("The data folder is the one that holds portfolio.yaml (see docs/local_data.md).")
    raw_data = _strip_quotes(input("Data folder: "))
    if not raw_data:
        print("No data folder given; nothing written.", file=sys.stderr)
        return None, None
    data_dir = Path(raw_data).expanduser()
    # Suggest a sibling 'out' folder for the <name>/data + <name>/out layout,
    # otherwise an 'out' folder inside the data folder.
    resolved_data = data_dir.resolve()
    suggested_out = (
        resolved_data.parent / "out" if resolved_data.name == "data" else resolved_data / "out"
    )
    raw_out = _strip_quotes(input(f"Output folder [{suggested_out}]: "))
    out_dir = Path(raw_out).expanduser() if raw_out else suggested_out
    return data_dir, out_dir


def main(argv=None) -> int:
    """CLI entry point for ``python -m tools.setup_local``."""
    parser = argparse.ArgumentParser(
        description="Point mortflow at your own data folder (writes git-ignored paths.local.yaml)."
    )
    parser.add_argument("--data", type=Path, default=None, help="folder that contains portfolio.yaml")
    parser.add_argument("--out", type=Path, default=None, help="folder for generated outputs")
    parser.add_argument("--check", action="store_true", help="print the current configuration and exit")
    parser.add_argument(
        "--reset", action="store_true", help="delete paths.local.yaml and use the bundled sample"
    )
    args = parser.parse_args(argv)

    if args.check and args.reset:
        parser.error("choose one of --check or --reset")

    if args.check:
        return cmd_check()
    if args.reset:
        return cmd_reset()

    data_dir = args.data
    out_dir = args.out
    if data_dir is None or out_dir is None:
        if data_dir is not None or out_dir is not None:
            parser.error("give both --data and --out, or neither to be asked")
        data_dir, out_dir = _prompt_folders()
        if data_dir is None or out_dir is None:
            return 1
    return configure(data_dir, out_dir)


if __name__ == "__main__":
    raise SystemExit(main())
