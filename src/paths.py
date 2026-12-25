"""Path resolution for mortgage_model.

This module decouples the code from where its input data and outputs live, so
the repository can be cloned to any machine and pointed at data that sits
elsewhere (for example a synced folder) without editing any source.

Resolution precedence, highest priority first:
    1. An explicit value passed by the caller (the ``cli`` argument).
    2. An environment variable (MORTGAGE_DATA_DIR / MORTGAGE_OUT_DIR).
    3. A git-ignored ``paths.local.yaml`` at the repository root.
    4. The repo default: ``<repo_root>/data`` when that folder holds a
       ``portfolio.yaml``, otherwise the bundled ``<repo_root>/data_sample``
       for data; ``<repo_root>/out`` for outputs.

The defaults mean a fresh clone runs on the bundled sample data with zero
configuration. To use your own data, either drop it into the git-ignored
``<repo_root>/data`` folder, or run ``python -m tools.setup_local`` to write
``paths.local.yaml`` (see docs/local_data.md). A configured data folder that
does not exist is ignored with a message on stderr, so a stale override never
blocks a valid one and never redirects a run in silence. A configured output
folder is honoured even when it does not exist yet: deleting the output folder
is normal, so the next run recreates it at the configured path (with a short
note on stderr).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import yaml


# Environment variables checked before falling back to config or defaults.
_DATA_DIR_ENV = "MORTGAGE_DATA_DIR"
_OUT_DIR_ENV = "MORTGAGE_OUT_DIR"

# Name of the git-ignored local override file, read from the repo root.
_LOCAL_PATHS_FILENAME = "paths.local.yaml"

# The git-ignored folder inside the repo a user may put their own data in.
# When it holds a portfolio.yaml it becomes the default data folder.
_IN_REPO_DATA_DIRNAME = "data"

# The bundled, committed demo data folder used when no real data is set up.
_SAMPLE_DATA_DIRNAME = "data_sample"

# Labels reported by the *_with_source helpers so a user can see which source
# supplied a folder (and the setup tool can print it).
_SOURCE_CLI = "CLI argument"
_SOURCE_ENV = "environment variable"
_SOURCE_LOCAL = "paths.local.yaml"

# Output-tree layout names. Shared so the tools that write the output folder and
# the tools that list or test it agree on one shape. The summary page
# (start_here.html) and the run history (runs/) keep their fixed names; the
# portfolio-wide reports live under PORTFOLIO_OUT_DIRNAME, and each property's
# frozen baseline lives under BASELINE_DIRNAME beside its model workbook and
# csv/ schedules.
PORTFOLIO_OUT_DIRNAME = "portfolio"
BASELINE_DIRNAME = "baseline"


def _repo_root() -> Path:
    """Return the repository root as an absolute path.

    This file lives at ``<repo_root>/src/paths.py``, so the root is the parent
    of the ``src`` directory that contains this module.
    """
    # parents[0] is the src/ directory; parents[1] is the repo root.
    return Path(__file__).resolve().parents[1]


def local_paths_file() -> Path:
    """Return the absolute path of the git-ignored ``paths.local.yaml`` file.

    One definition shared by the resolver and ``tools/setup_local.py``, so the
    setup tool always writes the exact file the resolver reads.
    """
    return _repo_root() / _LOCAL_PATHS_FILENAME


def _load_local_paths() -> dict:
    """Load ``paths.local.yaml`` from the repo root if it exists.

    Returns the parsed mapping, or an empty dict when the file is absent or
    empty. A missing file is a normal case (a fresh clone has none), so this
    never raises for that.
    """
    local_file = local_paths_file()
    if not local_file.exists():
        # No local override present: callers fall back to env vars or defaults.
        return {}
    # utf-8-sig tolerates a Windows-authored file that carries a BOM.
    with local_file.open("r", encoding="utf-8-sig") as handle:
        loaded = yaml.safe_load(handle)
    # An empty YAML document parses to None; normalise to an empty dict.
    return loaded or {}


def _default_data_dir() -> tuple[Path, str]:
    """Return the repo default data folder and a label describing it.

    A user who drops their own data into the git-ignored ``<repo_root>/data``
    folder gets it picked up with no configuration, as soon as that folder
    holds a ``portfolio.yaml``. Otherwise the bundled ``data_sample`` folder is
    the default, so a fresh clone still runs.
    """
    in_repo = _repo_root() / _IN_REPO_DATA_DIRNAME
    if (in_repo / "portfolio.yaml").is_file():
        return in_repo, "in-repo data folder"
    return _repo_root() / _SAMPLE_DATA_DIRNAME, "bundled sample data"


def _resolve_path(
    cli: str | None,
    env_name: str,
    local_value: str | None,
    default: Path,
    default_label: str,
    *,
    must_exist: bool = True,
) -> tuple[Path, str]:
    """Resolve a path and report which source supplied it.

    Explicit CLI values always win. Environment settings and the local YAML
    override are used next. For the data folder a configured location must
    exist; otherwise it is ignored with a message on stderr and the next source
    is tried, so a stale override never blocks a valid one. For the output
    folder (``must_exist=False``) a configured location is honoured even when it
    is missing: deleting the output folder is normal clean-up, so the run
    recreates it there instead of silently writing somewhere else.

    Returns ``(resolved path, source label)``.
    """
    if cli is not None and str(cli).strip() != "":
        return Path(cli).expanduser().resolve(), _SOURCE_CLI

    candidates = (
        (os.environ.get(env_name), f"{_SOURCE_ENV} {env_name}"),
        (local_value, _SOURCE_LOCAL),
    )
    for candidate, label in candidates:
        if candidate is None or str(candidate).strip() == "":
            continue
        path = Path(candidate).expanduser()
        if path.exists():
            return path.resolve(), label
        if not must_exist:
            print(
                f"[paths] {label} points to {path}, which does not exist yet; "
                "using it anyway (it will be created)",
                file=sys.stderr,
            )
            return path.resolve(), label
        # Ignored rather than used: say so, so a typo or a moved folder is
        # visible instead of quietly falling back to something else.
        print(
            f"[paths] {label} points to {path}, which does not exist; ignoring it",
            file=sys.stderr,
        )

    return default.resolve(), default_label


def resolve_data_dir_with_source(cli: str | None = None) -> tuple[Path, str]:
    """Resolve the data directory and report which source supplied it.

    Precedence: cli > existing MORTGAGE_DATA_DIR > existing paths.local.yaml
    'data_dir' > the repo default (``<repo_root>/data`` when it holds a
    portfolio.yaml, else ``<repo_root>/data_sample``). The source label names
    the winning source, so a user (or ``tools.setup_local --check``) can see
    where the folder came from.
    """
    local = _load_local_paths()
    default, default_label = _default_data_dir()
    return _resolve_path(cli, _DATA_DIR_ENV, local.get("data_dir"), default, default_label)


def resolve_data_dir(cli: str | None = None) -> Path:
    """Resolve the input-data directory as an absolute path.

    Precedence: cli > existing MORTGAGE_DATA_DIR > existing paths.local.yaml
    'data_dir' > the repo default. A configured folder that points to a missing
    location is ignored (with a message on stderr) so a stale override cannot
    block a valid local YAML path.
    """
    return resolve_data_dir_with_source(cli)[0]


def resolve_out_dir_with_source(cli: str | None = None) -> tuple[Path, str]:
    """Resolve the output directory and report which source supplied it.

    Precedence: cli > MORTGAGE_OUT_DIR > paths.local.yaml 'out_dir' >
    ``<repo_root>/out``. The source label names the winning source. A configured
    output folder is honoured even when it does not exist yet: tools create it
    on the next run, so deleting the output folder is safe.
    """
    local = _load_local_paths()
    return _resolve_path(
        cli,
        _OUT_DIR_ENV,
        local.get("out_dir"),
        _repo_root() / "out",
        "in-repo out folder",
        must_exist=False,
    )


def resolve_out_dir(cli: str | None = None) -> Path:
    """Resolve the output directory as an absolute path.

    Precedence: cli > MORTGAGE_OUT_DIR > paths.local.yaml 'out_dir' >
    <repo_root>/out. A configured output folder is used even if it does not
    exist yet; the run creates it again.
    """
    return resolve_out_dir_with_source(cli)[0]


def resolve_relative(base_file: str | Path, path: str | Path) -> Path:
    """Resolve ``path`` relative to the folder containing ``base_file``.

    If ``path`` is already absolute it is returned unchanged (resolved). This
    lets a data tree reference its own children by relative path, so the whole
    folder can be moved as one unit to any machine.
    """
    candidate = Path(path)
    if candidate.is_absolute():
        # Absolute paths are honoured as-is.
        return candidate.resolve()
    # Anchor the relative path on the directory of the referring file.
    return (Path(base_file).resolve().parent / candidate).resolve()