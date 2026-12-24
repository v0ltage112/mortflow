"""Shared fixtures and discovery helpers for the entire test suite.

This module centralises property discovery so every test exercises the same
scenarios.  Tweaks to data loading or CLI options therefore happen in one
place, keeping the rest of the suite focused on behavioural assertions.

Highlights
----------
* Loads enabled properties from ``data_sample/portfolio.yaml`` so the suite
  means the same thing on every machine (override with MORTGAGE_TEST_DATA_DIR).
* Skips valuation-only properties (no bank actuals) so the mortgage-focused
  tests parametrise over mortgage properties only.
* Supports ``--prop`` (case-insensitive substring filter) for selective runs.
* Provides cached fixtures for inputs, actuals, and engine outputs.
* Offers ``--diag`` to print discovery diagnostics when debugging.

If something goes wrong
-----------------------
* "No enabled properties matched" - double-check ``portfolio.yaml`` and
  the value passed via ``--prop``.
* Import errors - ensure the repo root was injected into ``sys.path`` (handled
  near the top of this file).

Phase 11 / S2 note: Property C (Property C, owned outright, PKR) is a
valuation-only property with no bank actuals. The shared ``case`` fixture below
feeds the mortgage, reconcile, and tax tests, which need a bank feed, so C is
excluded from discovery. Before this change, ``_load_cases`` read
``p["actuals"]`` for every enabled property and raised ``KeyError: 'actuals'``
at collection once C was enabled. C's behaviour is covered by
``tests/test_property_c_valuation.py`` and the golden master instead.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import os
import subprocess
import sys

import pytest
import yaml

# Make repo root importable (so `src` resolves cleanly)
_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

# Engine API
from src.engine import load_inputs, load_actuals, run_engine, compute_portal_style_metrics  # type: ignore  # noqa: E402
# Path helper shared with the engine and the tools (relative-path anchoring).
from src.paths import resolve_relative  # type: ignore  # noqa: E402
# The canonical slugify and "no mortgage" test live in the engine, so the test
# harness, the tools and the engine cannot drift apart.
from src.engine.helpers import slugify as _slugify  # type: ignore  # noqa: E402
from src.engine.kinds import is_valuation_only_entry as _is_valuation_only_entry  # type: ignore  # noqa: E402


# --------------------------- CLI options --------------------------------------

def pytest_addoption(parser):
    """Register CLI switches that control property discovery."""
    parser.addoption(
        "--prop",
        action="append",
        default=[],
        help="Filter properties by substring match against name/slug (e.g. --prop property-a).",
    )
    parser.addoption(
        "--diag",
        action="store_true",
        help="Print diagnostic info about discovered property cases during collection.",
    )


# --------------------------- helpers ------------------------------------------

def _is_valuation_only(p: dict) -> bool:
    """Return True when a portfolio entry is a no-mortgage, valuation-only property.

    A valuation-only property declares no ``actuals`` bank feed (the primary
    signal, matching the engine and tools/portfolio.py) or carries an
    owned-outright ``property_kind``. The shared ``case`` fixture drives the
    mortgage, reconcile, and tax tests, none of which have anything to assert
    without a bank feed, so these properties are excluded from the parametrised
    cases. Property C's behaviour is covered separately by
    ``tests/test_property_c_valuation.py`` and the golden master. Delegates to
    the canonical ``kinds.is_valuation_only_entry``.
    """
    return _is_valuation_only_entry(p)


@dataclass(frozen=True)
class Case:
    """Representation of a single property scenario pulled from YAML."""
    name: str
    slug: str
    kind: str
    inputs_path: Path
    actuals_path: Path
    out_dir: Path


def _test_data_dir() -> Path:
    """Return the data folder whose portfolio.yaml drives the parametrised cases.

    The bundled ``data_sample`` is the default, so the suite means the same
    thing on every machine and never depends on a local paths.local.yaml or on
    whichever real data folder that file points to. To run the behavioural
    tests against another data folder on purpose, set MORTGAGE_TEST_DATA_DIR
    to it (the golden master and the characterisation tests stay on the
    sample either way).
    """
    override = os.environ.get("MORTGAGE_TEST_DATA_DIR")
    if override is not None and override.strip() != "":
        return Path(override).expanduser().resolve()
    return _REPO_ROOT / "data_sample"


def _load_cases(prop_filters: List[str]) -> List[Case]:
    """Build the list of enabled mortgage properties from the test data folder.

    A property is included when it's marked ``enabled``, is not valuation-only,
    and matches the optional ``--prop`` filters supplied on the command line.
    The portfolio file is ``data_sample/portfolio.yaml`` (see
    ``_test_data_dir``), and each property's ``inputs`` and ``actuals`` are
    resolved relative to the ``portfolio.yaml`` folder so the data tree is
    self-contained and relocatable (P2/S2).

    P11/S2: valuation-only properties (owned outright, no bank actuals, such as
    Property C C in PKR) are skipped. The ``case`` fixture feeds mortgage,
    reconcile, and tax tests that need a bank feed, and a no-actuals property
    would also raise KeyError on ``p["actuals"]`` here.
    """
    pf = [p.lower() for p in (prop_filters or [])]
    port_path = _test_data_dir() / "portfolio.yaml"
    raw = yaml.safe_load(port_path.read_text(encoding="utf-8"))
    props = raw.get("properties", []) if isinstance(raw, dict) else []

    cases: List[Case] = []
    for p in props:
        if not p.get("enabled", False):
            continue
        # P11/S2: skip valuation-only properties. They have no bank actuals, so
        # the mortgage/reconcile/tax tests the `case` fixture drives cannot run
        # against them, and accessing p["actuals"] below would KeyError. Their
        # coverage lives in tests/test_property_c_valuation.py and the golden
        # master.
        if _is_valuation_only(p):
            continue
        name = p["name"]
        slug = _slugify(name)
        # substring filter on name or slug
        if pf and not any(f in slug or f in name.lower() for f in pf):
            continue
        cases.append(
            Case(
                name=name,
                slug=slug,
                kind=p.get("property_kind", ""),
                # P2/S2: resolve child paths relative to portfolio.yaml's own folder,
                # mirroring tools/portfolio.py and tools/baseline.py. portfolio.yaml now
                # stores folder-relative paths (e.g. "property-a/inputs.yaml"), not repo-relative.
                inputs_path=resolve_relative(port_path, p["inputs"]),
                actuals_path=resolve_relative(port_path, p["actuals"]),
                out_dir=Path("out") / (p.get("out_dir") or slug),
            )
        )
    return cases


# ---------------------- parametrisation hook ----------------------------------

def pytest_generate_tests(metafunc):
    """Parametrise the ``case`` fixture with discovered properties."""
    if "case" in metafunc.fixturenames:
        prop_filters = metafunc.config.getoption("--prop")
        cases = _load_cases(prop_filters)
        if metafunc.config.getoption("--diag"):
            print("\n[diag] discovered cases:")
            if not cases:
                print("  (none) - check portfolio.yaml and --prop filter")
            for c in cases:
                print(f"  - {c.slug}  | kind={c.kind}  | inputs={c.inputs_path}  | actuals={c.actuals_path}")
        if not cases:
            pytest.skip("No enabled properties matched (--prop filter or portfolio settings).", allow_module_level=True)
        metafunc.parametrize("case", cases, ids=[c.slug for c in cases], scope="session")


# --------------------------- fixtures -----------------------------------------

@pytest.fixture(scope="session")
def inputs_path(case: Case) -> Path:
    """Path to the YAML inputs for the current property case."""
    return case.inputs_path


@pytest.fixture(scope="session")
def actuals_path(case: Case) -> Path:
    """Path to the bank-actuals CSV for the current property case."""
    return case.actuals_path


@pytest.fixture(scope="session")
def inputs(inputs_path: Path):
    """Parsed loan inputs for the active case."""
    return load_inputs(inputs_path)


@pytest.fixture(scope="session")
def actuals_df(actuals_path: Path):
    """Loaded bank transactions for the active case."""
    return load_actuals(actuals_path)


@pytest.fixture(scope="session")
def engine_outputs(inputs, actuals_df):
    """Run the engine once per case and cache the result for reuse."""
    monthly, reconcile, events = run_engine(inputs, actuals_df)
    import pandas as pd
    assert all(isinstance(df, pd.DataFrame) for df in (monthly, reconcile, events))
    return monthly, reconcile, events


# Optional: pick a portal snapshot date from YAML if present
@pytest.fixture(scope="session")
def portal_snapshot_date(inputs_path: Path):
    """Pick the most recent portal snapshot date declared in YAML (if any)."""
    from datetime import date, datetime
    raw = yaml.safe_load(Path(inputs_path).read_text(encoding="utf-8"))
    snaps = (raw.get("reconcile", {}) or {}).get("snapshots", []) or []
    if not snaps:
        return None

    def as_date(x):
        if isinstance(x, date):
            return x
        return datetime.strptime(str(x), "%Y-%m-%d").date()

    latest = max(snaps, key=lambda s: as_date(s["date"]))
    return as_date(latest["date"])


@pytest.fixture(scope="session")
def portal_metrics(engine_outputs, inputs, portal_snapshot_date):
    """Precompute portal-style metrics when a snapshot date is available."""
    monthly, _, events = engine_outputs
    if portal_snapshot_date is None:
        return {}
    return compute_portal_style_metrics(portal_snapshot_date, inputs, events, monthly)


# --------------------------- shared sample runs -------------------------------
# The golden master, the output-layout characterisation, the output-structure and
# the portfolio-rollup suites all need the bundled sample rendered by the real
# command-line tools. Each module used to run the same subprocess pipelines into
# its own temporary folder, which repeated several seconds of work per module.
# These two session fixtures run them once and every module reads the same tree.

# The bundled sample portfolio, the same file run_sample.bat drives.
_SAMPLE_PORTFOLIO = _REPO_ROOT / "data_sample" / "portfolio.yaml"

# The sample properties, one per kind: slug -> (inputs YAML, actuals CSV or None).
# A valuation-only property has no bank feed, so its actuals are None and the
# engine is invoked without --actuals (which routes it to the valuation-only path).
_SAMPLE_PROPERTIES: Dict[str, Tuple[Path, Optional[Path]]] = {
    "property-a": (
        _REPO_ROOT / "data_sample" / "property_a" / "inputs.sample.yaml",
        _REPO_ROOT / "data_sample" / "property_a" / "actuals.sample.csv",
    ),
    "property-b": (
        _REPO_ROOT / "data_sample" / "property_b" / "inputs.sample.yaml",
        _REPO_ROOT / "data_sample" / "property_b" / "actuals.sample.csv",
    ),
    "property-c": (
        _REPO_ROOT / "data_sample" / "property_c" / "inputs.sample.yaml",
        None,
    ),
}


def _sample_cli_env(out_dir: Path) -> Dict[str, str]:
    """Return the environment for a child CLI run against the bundled sample.

    The data and output locations are forced through the environment so a
    developer's paths.local.yaml can never redirect a test run. Stdio is forced
    to UTF-8 because a pipe on Windows defaults to the legacy code page
    (cp1252), which cannot encode the characters some CLIs print.
    """
    env = dict(os.environ)
    env["MORTGAGE_DATA_DIR"] = str(_REPO_ROOT / "data_sample")
    env["MORTGAGE_OUT_DIR"] = str(out_dir)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


@pytest.fixture(scope="session")
def sample_pipeline_out(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Run the sample pipeline once per session and return its output root.

    Mirrors run_sample.bat: tools.pipeline runs the baselines first, then the
    portfolio batch, and records the run under ``runs/``. Every property folder
    and the portfolio rollup therefore hold the same files a real launcher run
    produces.
    """
    out_dir = tmp_path_factory.mktemp("sample_pipeline")
    subprocess.run(
        [
            sys.executable,
            "-m",
            "tools.pipeline",
            "--portfolio",
            str(_SAMPLE_PORTFOLIO),
            "--out",
            str(out_dir),
        ],
        cwd=str(_REPO_ROOT),  # repo root must be importable under -m
        env=_sample_cli_env(out_dir),
        check=True,  # raise immediately if the pipeline exits non-zero
    )
    return out_dir


@pytest.fixture(scope="session")
def sample_property_outputs(tmp_path_factory: pytest.TempPathFactory) -> Dict[str, Path]:
    """Run ``python -m src.engine`` once per bundled sample property.

    Each property runs into its own throwaway folder so a file-set assertion
    sees only that property's files. Returns slug -> output folder.
    """
    outputs: Dict[str, Path] = {}
    for slug, (inputs, actuals) in _SAMPLE_PROPERTIES.items():
        out_dir = tmp_path_factory.mktemp(slug)
        cmd = [
            sys.executable,
            "-m",
            "src.engine",
            "--inputs",
            str(inputs),
            "--out",
            str(out_dir),
        ]
        # --actuals only for a mortgage property; omitting it is the
        # valuation-only trigger the engine branches on.
        if actuals is not None:
            cmd += ["--actuals", str(actuals)]
        subprocess.run(
            cmd,
            cwd=str(_REPO_ROOT),  # repo root must be importable under -m
            env=_sample_cli_env(out_dir),
            check=True,  # raise immediately if the engine exits non-zero
        )
        outputs[slug] = out_dir
    return outputs