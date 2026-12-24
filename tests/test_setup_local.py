# tests/test_setup_local.py
"""Tests for tools/setup_local.py: wiring a machine to its own data folder.

These tests drive the setup tool against throwaway folders. They check that a
good data folder produces the git-ignored paths.local.yaml the resolver then
reads, that a data folder without portfolio.yaml is refused rather than
written, and that --check and --reset behave. Every test points the resolver at
a temporary repo root, so a developer's real paths.local.yaml is never touched.
"""
from __future__ import annotations

import yaml
import pytest

from src import paths
from tools import setup_local


@pytest.fixture()
def fake_repo(tmp_path, monkeypatch):
    """A throwaway repo root shared by the resolver and the setup tool."""
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.setattr(paths, "_repo_root", lambda: repo)
    monkeypatch.delenv("MORTGAGE_DATA_DIR", raising=False)
    monkeypatch.delenv("MORTGAGE_OUT_DIR", raising=False)
    return repo


@pytest.fixture()
def data_dir(tmp_path):
    """A usable data folder: a portfolio.yaml with one enabled property."""
    d = tmp_path / "my-data"
    d.mkdir()
    (d / "portfolio.yaml").write_text(
        "portfolio_name: Test\n"
        "properties:\n"
        "  - name: P1\n"
        "    enabled: true\n"
        "  - name: P2\n"
        "    enabled: false\n",
        encoding="utf-8",
    )
    return d


def test_configure_writes_local_paths_and_creates_out(fake_repo, data_dir, tmp_path, capsys):
    """--data/--out writes paths.local.yaml, creates the out folder, reports."""
    out_dir = tmp_path / "my-out"  # does not exist yet
    rc = setup_local.main(["--data", str(data_dir), "--out", str(out_dir)])
    assert rc == 0

    config = fake_repo / "paths.local.yaml"
    assert config.is_file()
    written = yaml.safe_load(config.read_text(encoding="utf-8"))
    # Forward slashes even for Windows paths, so the YAML needs no escaping.
    assert written["data_dir"] == data_dir.resolve().as_posix()
    assert written["out_dir"] == out_dir.resolve().as_posix()
    # The resolver only uses a configured out folder that exists; the tool
    # creates it so the next run picks it up.
    assert out_dir.is_dir()
    out = capsys.readouterr().out
    assert "1 enabled property" in out


def test_resolver_reads_what_the_setup_tool_wrote(fake_repo, data_dir, tmp_path):
    """The file the tool writes is the file the resolver reads."""
    out_dir = tmp_path / "my-out"
    assert setup_local.main(["--data", str(data_dir), "--out", str(out_dir)]) == 0

    got_data, data_source = paths.resolve_data_dir_with_source()
    got_out, out_source = paths.resolve_out_dir_with_source()
    assert got_data.resolve() == data_dir.resolve()
    assert got_out.resolve() == out_dir.resolve()
    assert data_source == "paths.local.yaml"
    assert out_source == "paths.local.yaml"


def test_configure_refuses_a_data_folder_without_portfolio(fake_repo, tmp_path, capsys):
    """A folder without portfolio.yaml is refused and nothing is written."""
    not_data = tmp_path / "not-data"
    not_data.mkdir()
    rc = setup_local.main(["--data", str(not_data), "--out", str(tmp_path / "out")])
    assert rc == 1
    err = capsys.readouterr().err
    assert "portfolio.yaml" in err
    assert not (fake_repo / "paths.local.yaml").exists()


def test_configure_needs_both_flags_or_neither(fake_repo, data_dir):
    """Half a configuration is a usage error, not a silent guess."""
    with pytest.raises(SystemExit):
        setup_local.main(["--data", str(data_dir)])


def test_check_reports_the_configured_folders(fake_repo, data_dir, tmp_path, capsys):
    """--check prints the resolved folders, their source, and the property count."""
    out_dir = tmp_path / "my-out"
    setup_local.main(["--data", str(data_dir), "--out", str(out_dir)])
    capsys.readouterr()

    rc = setup_local.main(["--check"])
    out = capsys.readouterr().out
    assert rc == 0
    assert str(data_dir.resolve()) in out
    assert "paths.local.yaml" in out
    assert "1 enabled property" in out


def test_check_falls_back_to_the_bundled_sample_with_no_config(fake_repo, capsys):
    """With no config and no ./data folder, --check reports the bundled sample."""
    sample = fake_repo / "data_sample"
    sample.mkdir()
    (sample / "portfolio.yaml").write_text(
        "properties:\n  - name: P\n    enabled: true\n", encoding="utf-8"
    )

    rc = setup_local.main(["--check"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "bundled sample data" in out


def test_check_reports_a_missing_data_folder(fake_repo, capsys):
    """A data folder that cannot be used makes --check exit non-zero."""
    # fake_repo has no data_sample and no ./data folder, so nothing is usable.
    rc = setup_local.main(["--check"])
    assert rc == 1


def test_reset_removes_paths_local_yaml(fake_repo, data_dir, tmp_path, capsys):
    """--reset deletes the file; resetting again is a no-op, not an error."""
    setup_local.main(["--data", str(data_dir), "--out", str(tmp_path / "my-out")])
    config = fake_repo / "paths.local.yaml"
    assert config.exists()

    assert setup_local.main(["--reset"]) == 0
    assert not config.exists()
    assert setup_local.main(["--reset"]) == 0


def test_write_local_paths_keeps_other_keys(tmp_path):
    """Rewriting paths.local.yaml keeps any hand-added keys."""
    config = tmp_path / "paths.local.yaml"
    config.write_text("data_dir: old\nnote: keep me\n", encoding="utf-8")
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    setup_local.write_local_paths(data_dir, tmp_path / "out", config_file=config)
    written = yaml.safe_load(config.read_text(encoding="utf-8"))
    assert written["note"] == "keep me"
    assert written["data_dir"] == data_dir.resolve().as_posix()


def test_prompt_suggests_a_sibling_out_folder(tmp_path, monkeypatch):
    """The interactive prompt suggests <parent>/out for a .../data folder."""
    data_dir = tmp_path / "my-model" / "data"
    data_dir.mkdir(parents=True)
    answers = iter([f'"{data_dir}"', ""])  # quoted path, then accept the default
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))

    got_data, got_out = setup_local._prompt_folders()
    assert got_data == data_dir
    assert got_out.resolve() == (tmp_path / "my-model" / "out").resolve()
