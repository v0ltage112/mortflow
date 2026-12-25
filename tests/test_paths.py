# tests/test_paths.py
"""Tests for the Phase 2 path resolver (src/paths.py).

These tests pin the resolver contract introduced in P2/S1:

* precedence is CLI > environment > paths.local.yaml > repo defaults, and
* resolve_relative anchors relative paths on the base file's parent while
  leaving absolute paths untouched.

The tests are deterministic on any machine: they set and clear their own
environment variables via monkeypatch, and the bare-default cases stub out
paths.local.yaml so the repo defaults are exercised everywhere (a real local
file would legitimately override them, which used to hide a stale expectation).
"""
from pathlib import Path

from src.paths import (
    local_paths_file,
    resolve_data_dir,
    resolve_data_dir_with_source,
    resolve_out_dir,
    resolve_out_dir_with_source,
    resolve_relative,
)

# Repo root mirrors src/paths.py's own _repo_root() (parents[1] of this file,
# since tests/ sits directly under the repo root).
REPO_ROOT = Path(__file__).resolve().parents[1]


def test_cli_value_wins_for_data_dir(tmp_path):
    """An explicit CLI value is returned verbatim (resolved)."""
    # The CLI argument is the highest-priority source, so the result is tmp_path.
    assert resolve_data_dir(str(tmp_path)).resolve() == tmp_path.resolve()


def test_cli_value_wins_for_out_dir(tmp_path):
    """An explicit CLI value is returned verbatim (resolved) for the out dir."""
    assert resolve_out_dir(str(tmp_path)).resolve() == tmp_path.resolve()


def test_env_used_when_no_cli_data_dir(tmp_path, monkeypatch):
    """With no CLI value, MORTGAGE_DATA_DIR drives the result."""
    # Set the env var; monkeypatch restores the previous value at teardown.
    monkeypatch.setenv("MORTGAGE_DATA_DIR", str(tmp_path))
    assert resolve_data_dir().resolve() == tmp_path.resolve()


def test_env_used_when_no_cli_out_dir(tmp_path, monkeypatch):
    """With no CLI value, MORTGAGE_OUT_DIR drives the result."""
    monkeypatch.setenv("MORTGAGE_OUT_DIR", str(tmp_path))
    assert resolve_out_dir().resolve() == tmp_path.resolve()


def test_missing_env_data_override_falls_back_to_local_paths(monkeypatch, tmp_path):
    """A stale data-dir override should not block a valid local-path override."""
    local_data = tmp_path / "local-data"
    local_data.mkdir()

    monkeypatch.setenv("MORTGAGE_DATA_DIR", str(tmp_path / "missing"))
    monkeypatch.setattr("src.paths._load_local_paths", lambda: {"data_dir": str(local_data)})

    assert resolve_data_dir().resolve() == local_data.resolve()


def test_missing_configured_out_dir_is_honoured_and_recreated(tmp_path, monkeypatch, capsys):
    """Deleting the output folder is normal: the configured path is still used."""
    deleted_out = tmp_path / "out-deleted-by-hand"
    monkeypatch.setenv("MORTGAGE_OUT_DIR", str(deleted_out))
    monkeypatch.setattr("src.paths._load_local_paths", lambda: {})

    resolved, source = resolve_out_dir_with_source()

    assert resolved.resolve() == deleted_out.resolve()
    assert "MORTGAGE_OUT_DIR" in source
    assert "does not exist yet" in capsys.readouterr().err


def test_deleted_paths_local_out_dir_still_resolves(tmp_path, monkeypatch, capsys):
    """A paths.local.yaml output folder that was deleted still wins."""
    deleted_out = tmp_path / "drive" / "out"
    monkeypatch.delenv("MORTGAGE_OUT_DIR", raising=False)
    monkeypatch.setattr("src.paths._load_local_paths", lambda: {"out_dir": str(deleted_out)})

    resolved, source = resolve_out_dir_with_source()

    assert resolved.resolve() == deleted_out.resolve()
    assert source == "paths.local.yaml"
    assert "will be created" in capsys.readouterr().err


def test_cli_overrides_env_data_dir(tmp_path, monkeypatch):
    """A CLI value takes priority over the environment variable."""
    env_dir = tmp_path / "from_env"
    cli_dir = tmp_path / "from_cli"
    monkeypatch.setenv("MORTGAGE_DATA_DIR", str(env_dir))
    # CLI wins, so the env value is ignored.
    assert resolve_data_dir(str(cli_dir)).resolve() == cli_dir.resolve()


def test_cli_overrides_env_out_dir(tmp_path, monkeypatch):
    """A CLI value takes priority over the environment variable for the out dir."""
    env_dir = tmp_path / "from_env"
    cli_dir = tmp_path / "from_cli"
    monkeypatch.setenv("MORTGAGE_OUT_DIR", str(env_dir))
    assert resolve_out_dir(str(cli_dir)).resolve() == cli_dir.resolve()


def test_default_data_dir_is_repo_data_sample(tmp_path, monkeypatch):
    """With no CLI, no env and no local config, the data dir is <repo>/data_sample.

    The in-repo default is the tracked demo data, so a fresh clone runs with no
    configuration. A user's own data is opted into three ways: dropped into the
    git-ignored <repo>/data folder (which then becomes the default), through
    paths.local.yaml, or through MORTGAGE_DATA_DIR.
    """
    # Neutralise any real paths.local.yaml so the default is exercised on every
    # machine. Skipping instead would let a stale default pass unnoticed.
    monkeypatch.setattr("src.paths._load_local_paths", lambda: {})
    # Ensure the environment does not interfere with the default lookup.
    monkeypatch.delenv("MORTGAGE_DATA_DIR", raising=False)
    # Point the resolver at a throwaway repo root with no data folder, so this
    # stays hermetic even on a machine that keeps its own data in <repo>/data.
    monkeypatch.setattr("src.paths._repo_root", lambda: tmp_path)
    assert resolve_data_dir().resolve() == (tmp_path / "data_sample").resolve()


def test_default_data_dir_prefers_in_repo_data_folder(tmp_path, monkeypatch):
    """An in-repo ./data folder holding portfolio.yaml becomes the default.

    This is the zero-config route for a user's own data: the folder is
    git-ignored, so dropping data there keeps it private and needs no config.
    """
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "portfolio.yaml").write_text(
        "properties: []\n", encoding="utf-8"
    )
    monkeypatch.setattr("src.paths._repo_root", lambda: tmp_path)
    monkeypatch.setattr("src.paths._load_local_paths", lambda: {})
    monkeypatch.delenv("MORTGAGE_DATA_DIR", raising=False)

    resolved, source = resolve_data_dir_with_source()
    assert resolved.resolve() == (tmp_path / "data").resolve()
    assert source == "in-repo data folder"


def test_default_out_dir_is_repo_out(monkeypatch):
    """With no CLI, no env and no local config, the out dir is <repo>/out."""
    monkeypatch.setattr("src.paths._load_local_paths", lambda: {})
    monkeypatch.delenv("MORTGAGE_OUT_DIR", raising=False)
    assert resolve_out_dir().resolve() == (REPO_ROOT / "out").resolve()


def test_with_source_reports_where_the_folder_came_from(tmp_path, monkeypatch):
    """The *_with_source helpers name the winning source (paths.local.yaml here)."""
    local_data = tmp_path / "local-data"
    local_out = tmp_path / "local-out"
    local_data.mkdir()
    local_out.mkdir()
    monkeypatch.delenv("MORTGAGE_DATA_DIR", raising=False)
    monkeypatch.delenv("MORTGAGE_OUT_DIR", raising=False)
    monkeypatch.setattr(
        "src.paths._load_local_paths",
        lambda: {"data_dir": str(local_data), "out_dir": str(local_out)},
    )

    data_dir, data_source = resolve_data_dir_with_source()
    out_dir, out_source = resolve_out_dir_with_source()
    assert data_dir.resolve() == local_data.resolve()
    assert out_dir.resolve() == local_out.resolve()
    assert data_source == "paths.local.yaml"
    assert out_source == "paths.local.yaml"


def test_cli_source_is_reported(tmp_path):
    """An explicit CLI value is reported as coming from the CLI argument."""
    _, source = resolve_data_dir_with_source(str(tmp_path))
    assert source == "CLI argument"


def test_missing_configured_folder_is_reported(tmp_path, monkeypatch, capsys):
    """A configured folder that does not exist is ignored and reported on stderr.

    The fallback still happens (so a stale override never blocks a run), but it
    is no longer silent, so a typo or a moved folder is visible.
    """
    local_data = tmp_path / "local-data"
    local_data.mkdir()
    missing = tmp_path / "does-not-exist"
    monkeypatch.setenv("MORTGAGE_DATA_DIR", str(missing))
    monkeypatch.setattr("src.paths._load_local_paths", lambda: {"data_dir": str(local_data)})

    assert resolve_data_dir().resolve() == local_data.resolve()
    err = capsys.readouterr().err
    assert "MORTGAGE_DATA_DIR" in err
    assert "does not exist" in err


def test_local_paths_file_sits_at_the_repo_root():
    """local_paths_file() names the git-ignored file the resolver reads."""
    assert local_paths_file() == REPO_ROOT / "paths.local.yaml"


def test_resolve_relative_leaves_absolute_unchanged(tmp_path):
    """An absolute path is returned unchanged regardless of the base file."""
    base = tmp_path / "inputs.yaml"
    absolute = tmp_path / "elsewhere" / "tenancy.local.yaml"
    # Absolute inputs must pass through (resolved) without being re-anchored.
    assert resolve_relative(base, str(absolute)).resolve() == absolute.resolve()


def test_resolve_relative_anchors_on_base_parent(tmp_path):
    """A relative path is anchored on the base file's parent directory."""
    base = tmp_path / "inputs.yaml"
    # "tenancy.local.yaml" should resolve beside inputs.yaml, i.e. in tmp_path.
    got = resolve_relative(base, "tenancy.local.yaml")
    assert got.resolve() == (tmp_path / "tenancy.local.yaml").resolve()


def test_resolve_relative_accepts_path_and_str(tmp_path):
    """Both str and Path inputs are accepted and produce the same result."""
    base = tmp_path / "inputs.yaml"
    as_str = resolve_relative(str(base), "tenancy.sample.yaml")
    as_path = resolve_relative(base, Path("tenancy.sample.yaml"))
    expected = (tmp_path / "tenancy.sample.yaml").resolve()
    assert as_str.resolve() == expected
    assert as_path.resolve() == expected