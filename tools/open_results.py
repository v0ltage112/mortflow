# tools/open_results.py
"""Open the latest results page (or the results folder) in the normal viewer.

Finance-readable summary
------------------------
``python -m mortflow open`` is the "show me the results" button. It looks in
the configured output folder for ``start_here.html`` and opens it in the default
browser; when that page does not exist yet it opens the output folder instead.
Nothing is changed on disk.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Optional, Sequence

from src.paths import resolve_out_dir

PAGE_FILENAME = "start_here.html"


def find_results(out_root: Path) -> Path:
    """Return the page to open: start_here.html when present, else the folder."""
    out_root = Path(out_root)
    page = out_root / PAGE_FILENAME
    return page if page.is_file() else out_root


def _open_path(path: Path) -> None:
    """Open a file or folder with the operating system's default viewer."""
    path = Path(path)
    if sys.platform.startswith("win"):
        os.startfile(str(path))  # type: ignore[attr-defined]
        return
    if path.is_file():
        webbrowser.open(path.resolve().as_uri())
        return
    opener = "open" if sys.platform == "darwin" else "xdg-open"
    subprocess.run([opener, str(path)], check=False)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entry point: open the latest start_here.html or the output folder."""
    parser = argparse.ArgumentParser(
        description="Open the latest results page (start_here.html) or the output folder."
    )
    parser.add_argument("--out", type=Path, default=None, help="Output folder (overrides config)")
    args = parser.parse_args(argv)

    out_root = resolve_out_dir(str(args.out) if args.out is not None else None)
    if not out_root.exists():
        print(
            f"[open] the output folder does not exist yet: {out_root}. Run mortflow first.",
            file=sys.stderr,
        )
        return 1
    target = find_results(out_root)
    print(f"[open] opening {target}")
    _open_path(target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
