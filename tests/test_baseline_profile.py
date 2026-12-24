# tests/test_baseline_profile.py
"""The baseline run must honour the lender profile, exactly like a normal run.

The baseline tool writes its effective inputs into the output folder for audit
and then loads that copy. The lender profile lives beside the property folders
in the data tree, so the loader is told where that data tree is. Without it the
baseline silently lost the overpayment-cap allowance and fell back to
day-clamped projected payment dates (a gap against the normal schedule).
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from src.engine import load_inputs
from tools.baseline import _run_single

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DIR = REPO_ROOT / "data_sample"
LENDERS_DIR = SAMPLE_DIR / "lenders"
SAMPLE_A_INPUTS = SAMPLE_DIR / "property_a" / "inputs.sample.yaml"
SAMPLE_A_ACTUALS = SAMPLE_DIR / "property_a" / "actuals.sample.csv"

# max(10% of the 2123.44 instalment, EUR 65 floor) under the sample profile.
SAMPLE_A_CAP_ALLOWANCE = 212.34


@pytest.fixture(scope="module")
def baseline_a(tmp_path_factory) -> Path:
    """Run the baseline tool for the sample investment property once."""
    out_dir = tmp_path_factory.mktemp("baseline_a")
    _run_single(SAMPLE_A_INPUTS, SAMPLE_A_ACTUALS, out_dir, strict_baseline=False)
    return out_dir


def test_baseline_loads_the_lender_profile(baseline_a: Path):
    """The effective inputs copy resolves the same profile as the originals."""
    original = load_inputs(SAMPLE_A_INPUTS)
    assert original.profile is not None

    effective_path = baseline_a / "baseline.effective.inputs.yaml"
    # Passing the data tree's lenders folder is what the baseline tool does;
    # the profile must survive the copy into the output folder.
    loaded = load_inputs(effective_path, lenders_dir=LENDERS_DIR)
    assert loaded.profile is not None
    assert loaded.profile.lender_id == original.profile.lender_id


def test_baseline_monthly_carries_the_overpayment_cap_allowance(baseline_a: Path):
    """Baseline rows show the same cap allowance and flag the normal run does."""
    monthly = pd.read_csv(baseline_a / "csv" / "baseline_monthly.csv")
    allowances = monthly["overpayment_cap_allowance_eur"].dropna()
    assert not allowances.empty
    assert (allowances == SAMPLE_A_CAP_ALLOWANCE).all()
    flags = monthly["overpayment_cap_flag"].dropna()
    assert not flags.empty
    assert flags.isin(["ok", "approaching", "breached"]).all()


def test_baseline_projected_dates_use_modified_following(baseline_a: Path):
    """Projected debits roll off weekends like the normal schedule's do."""
    monthly = pd.read_csv(baseline_a / "csv" / "baseline_monthly.csv")
    payment_date_by_ym = monthly.set_index("ym")["payment_date"]
    # The 5th of April 2026 is a Sunday: it rolls forward to Tuesday the 7th.
    assert payment_date_by_ym.loc[202604] == "2026-04-07"
    # The 5th of December 2026 is a Saturday: it rolls forward to Monday the 7th.
    assert payment_date_by_ym.loc[202612] == "2026-12-07"
