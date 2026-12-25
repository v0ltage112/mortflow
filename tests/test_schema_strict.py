# tests/test_schema_strict.py
"""Phase 3: fail-fast unknown keys and legacy-key deprecation warnings."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

from src.engine.schema import load_inputs

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SAMPLE_A = _REPO_ROOT / "data_sample" / "property_a" / "inputs.sample.yaml"


@pytest.fixture
def inputs_copy(tmp_path):
    """A copy of Property A's inputs in a mini data tree with the lenders dir."""
    data = tmp_path / "data"
    prop = data / "property_x"
    prop.mkdir(parents=True)
    shutil.copyfile(_SAMPLE_A, prop / "inputs.yaml")
    shutil.copytree(_REPO_ROOT / "data_sample" / "lenders", data / "lenders")
    return prop / "inputs.yaml"


def _mutate(path: Path, mutate) -> None:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    mutate(raw)
    path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")


def test_unknown_top_level_block_fails_fast(inputs_copy):
    """An unknown top-level block is a config error, not silently ignored."""
    _mutate(inputs_copy, lambda raw: raw.__setitem__("bogus_block", {"x": 1}))
    with pytest.raises(ValueError) as excinfo:
        load_inputs(inputs_copy)
    assert "bogus_block: unknown top-level block" in str(excinfo.value)


def test_unknown_nested_key_fails_fast(inputs_copy):
    """An unknown key inside a known block is a config error too."""
    def mutate(raw):
        raw["loan"]["mystery_field"] = 1

    _mutate(inputs_copy, mutate)
    with pytest.raises(ValueError) as excinfo:
        load_inputs(inputs_copy)
    assert "loan.mystery_field: unknown key" in str(excinfo.value)


def test_retired_key_loads_with_a_deprecation_warning(inputs_copy, capsys):
    """A retired legacy key still loads and warns with its replacement."""
    def mutate(raw):
        raw["loan"]["overpayment_cap_pct"] = 0.10

    _mutate(inputs_copy, mutate)
    inputs = load_inputs(inputs_copy)
    assert inputs.contracts, "a retired key must not stop the file loading"
    assert "overpayment_cap_pct is deprecated" in capsys.readouterr().err


def test_inert_key_loads_without_a_warning(inputs_copy, capsys):
    """An inert (not-retired) key is accepted silently by the loader."""
    def mutate(raw):
        raw.setdefault("output", {})["locale"] = "en_IE"

    _mutate(inputs_copy, mutate)
    load_inputs(inputs_copy)
    assert "warning" not in capsys.readouterr().err
