"""tests/test_cli_console_encoding.py
The CLIs must run on a console that is not UTF-8 (the Windows default).

The other subprocess tests force ``PYTHONUTF8=1`` and ``PYTHONIOENCODING=utf-8``
on their children so their output stays portable, which also hides a real
defect: on a plain Windows console the child writes to the legacy code page
(cp1252), so any non-ASCII character the CLI prints raises UnicodeEncodeError
and kills the run. These tests run the two pipeline entry points the way the
``.bat`` launchers do, with a cp1252 stdout and no UTF-8 mode.

The portfolio is a one-property throwaway pointing at the bundled Property A,
so both CLIs print their status lines without paying for the whole sample
portfolio in each module.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

# Repo root mirrors the other subprocess helpers: tests/ sits under the root.
REPO_ROOT = Path(__file__).resolve().parents[1]
PROPERTY_A = REPO_ROOT / "data_sample" / "property_a"


@pytest.fixture(scope="module")
def one_property_portfolio(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Write a throwaway portfolio holding only the bundled Property A.

    Finance note: Property A is a mortgage property, so the baseline tool
    builds a baseline for it and the portfolio tool runs the engine and the
    rollup; both CLIs print their status lines, which is what the console
    encoding test needs to see.
    """
    folder = tmp_path_factory.mktemp("console_portfolio")
    data = {
        "portfolio_name": "Console encoding portfolio",
        "properties": [
            {
                "name": "Property A",
                "property_kind": "investment",
                # Absolute sample paths, so the throwaway portfolio in the temp
                # folder resolves the bundled data.
                "inputs": str((PROPERTY_A / "inputs.sample.yaml").resolve()),
                "actuals": str((PROPERTY_A / "actuals.sample.csv").resolve()),
                "enabled": True,
                "out_dir": "property-a",
                "tax_enabled": False,
            }
        ],
    }
    path = folder / "portfolio.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def _legacy_console_env() -> dict:
    """Return an environment that behaves like a default Windows console.

    ``PYTHONIOENCODING=cp1252`` pins the legacy code page on every platform, and
    ``PYTHONUTF8`` must be absent because UTF-8 mode overrides it. Without this
    the child would silently use UTF-8 and the test would prove nothing.
    """
    env = dict(os.environ)
    env["MORTGAGE_DATA_DIR"] = str(REPO_ROOT / "data_sample")
    env["PYTHONIOENCODING"] = "cp1252"
    # UTF-8 mode would override the code page forced above; drop it if set.
    env.pop("PYTHONUTF8", None)
    return env


@pytest.mark.parametrize("module", ["tools.baseline", "tools.portfolio"])
def test_cli_survives_a_legacy_console_code_page(
    module: str, one_property_portfolio: Path, tmp_path: Path
) -> None:
    """Each pipeline CLI must exit 0 when stdout is cp1252, not UTF-8."""
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            module,
            "--portfolio",
            str(one_property_portfolio),
            "--out",
            str(tmp_path),
        ],
        cwd=str(REPO_ROOT),  # repo root must be importable under -m
        env=_legacy_console_env(),
        capture_output=True,
        text=True,
        errors="replace",
    )
    # A UnicodeEncodeError shows up as a non-zero exit and a traceback on stderr,
    # so assert on both to name the fault plainly if it ever comes back.
    assert "UnicodeEncodeError" not in result.stderr, (
        f"{module} printed a character its console could not encode:\n"
        f"{result.stderr[-1500:]}"
    )
    assert result.returncode == 0, (
        f"{module} failed on a cp1252 console (exit {result.returncode}):\n"
        f"{result.stderr[-1500:]}"
    )
