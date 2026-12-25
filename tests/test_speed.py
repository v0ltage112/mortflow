# tests/test_speed.py
"""Speed and architecture guards: light imports and the in-process runner."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]


def test_doctor_import_does_not_load_pandas():
    """Preflight stays light: importing tools.doctor must not import pandas."""
    result = subprocess.run(
        [sys.executable, "-c", "import sys, tools.doctor; print('pandas' in sys.modules)"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "False"


def test_engine_facade_import_is_lazy():
    """Importing src.engine must not pull in the heavy modules until used."""
    result = subprocess.run(
        [sys.executable, "-c", "import sys, src.engine; print('pandas' in sys.modules)"],
        cwd=str(_REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "False"


def test_run_property_in_process_writes_outputs(tmp_path):
    """The in-process runner writes the per-property files without a subprocess."""
    from src.engine.cli import run_property

    property_a = _REPO_ROOT / "data_sample" / "property_a"
    run_property(
        property_a / "inputs.sample.yaml",
        property_a / "actuals.sample.csv",
        tmp_path,
    )
    assert (tmp_path / "csv" / "schedule_monthly.csv").is_file()
    assert (tmp_path / "property-a_model.xlsx").is_file()
