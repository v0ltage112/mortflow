# tests/test_schema_loaders.py
"""Unit tests for the input loaders: raw read, one-parse variant, strict YAML.

Finance-readable summary
------------------------
The engine reads `inputs.yaml` once per run and hands the parsed `Inputs` plus
the raw mapping to the callers that still need raw settings (portal snapshots,
tax switches, the valuation-only block). These tests pin that the one-parse
loader returns exactly what `load_inputs` returns, that the raw mapping is the
same one the strict loader reads, and that a duplicated YAML block still fails
loudly whichever entry point is used.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from src.engine.schema import load_inputs, load_inputs_with_raw, read_inputs_raw

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_INPUTS = REPO_ROOT / "data_sample" / "property_a" / "inputs.sample.yaml"


def test_load_inputs_with_raw_matches_load_inputs():
    """The one-parse loader returns the same Inputs as load_inputs, plus the raw mapping."""
    plain = load_inputs(SAMPLE_INPUTS)
    combined, raw = load_inputs_with_raw(SAMPLE_INPUTS)

    assert combined == plain
    # The raw mapping is the parsed YAML the Inputs were built from.
    assert raw == read_inputs_raw(SAMPLE_INPUTS)
    assert raw["meta"]["name"] == "Property A"
    assert "loan" in raw and "contracts" in raw["loan"]


def test_read_inputs_raw_rejects_duplicate_keys(tmp_path):
    """A duplicated top-level block fails through the raw reader too, not just load_inputs.

    Why we care
    -----------
    Stock YAML keeps the last of two blocks with the same name, so a file with
    two `tax:` sections would silently drop one set of rules. Every caller reads
    through the same strict loader, so the raw view and the parsed view can
    never disagree about which block won.
    """
    duplicated = tmp_path / "inputs.yaml"
    duplicated.write_text(
        "tax:\n  enabled: true\ntax:\n  enabled: false\n",
        encoding="utf-8",
    )

    with pytest.raises(yaml.YAMLError, match="duplicate key"):
        read_inputs_raw(duplicated)
    with pytest.raises(yaml.YAMLError, match="duplicate key"):
        load_inputs_with_raw(duplicated)
    with pytest.raises(yaml.YAMLError, match="duplicate key"):
        load_inputs(duplicated)
