"""Meta block handling: optional, but unknown keys now fail fast (Phase 3)."""

from pathlib import Path

import pytest
import yaml

from src.engine import load_inputs


def test_unknown_meta_key_fails_fast(inputs_path, tmp_path):
    """An unknown key inside ``meta`` is rejected with an actionable message.

    Why we care
    -----------
    Phase 3 replaced the old silent-ignore policy: a typo (or a stray note) under
    ``meta`` used to be dropped without a word, which could hide a misspelled
    real field. The loader now fails the run and names the key, so the file is
    fixed rather than silently wrong.
    """

    raw = yaml.safe_load(Path(inputs_path).read_text(encoding="utf-8"))
    raw["meta"] = {"note": "harmless testing block"}
    tmp_inputs = tmp_path / "inputs.yaml"
    tmp_inputs.write_text(yaml.safe_dump(raw), encoding="utf-8")

    with pytest.raises(ValueError) as excinfo:
        load_inputs(tmp_inputs)
    assert "meta.note: unknown key" in str(excinfo.value)


def test_meta_block_is_optional(inputs_path, tmp_path):
    """A file with no ``meta`` block still loads (the block is optional)."""
    raw = yaml.safe_load(Path(inputs_path).read_text(encoding="utf-8"))
    raw.pop("meta", None)
    tmp_inputs = tmp_path / "inputs.yaml"
    tmp_inputs.write_text(yaml.safe_dump(raw), encoding="utf-8")

    inputs = load_inputs(tmp_inputs)
    assert inputs.meta is not None
    assert inputs.contracts, "the mortgage loan still loads without a meta block"

