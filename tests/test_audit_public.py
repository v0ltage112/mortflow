# tests/test_audit_public.py
"""Tests for the public-repo privacy audit in ``tools/audit_public.py``.

The codenames the audit forbids are assembled from fragments here so this test
file never contains the words it is checking for.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from tools.audit_public import (
    audit_repository,
    content_findings,
    forbidden_path_findings,
)

_CODENAMES = ["Gan" + "don", "Somer" + "ton", "Para" + "gon"]
# Identifier-shaped test values are assembled from fragments so this file never
# contains a literal Eircode or IBAN for the audit to flag.
_IBAN_TEXT = "IE29" + "AIBK" + "93115212345678"
_EIRCODE_TEXT = "D02" + " " + "X285"


def test_forbidden_paths_flag_private_locations():
    """Private folders and local overrides are flagged; public paths are not."""
    tracked = [
        "data/portfolio.yaml",
        "out/portfolio_summary.csv",
        "_private/agent_handoff/AGENT_STATUS.md",
        "paths.local.yaml",
        "data/property_a/tenancy.local.yaml",
        "data_sample/portfolio.yaml",
        "docs/local_data.md",
        "src/engine/schema.py",
    ]
    flagged = {path for path, _reason in forbidden_path_findings(tracked)}
    assert flagged == {
        "data/portfolio.yaml",
        "out/portfolio_summary.csv",
        "_private/agent_handoff/AGENT_STATUS.md",
        "paths.local.yaml",
        "data/property_a/tenancy.local.yaml",
    }


def test_content_findings_flag_codenames_and_identifiers():
    """The retired codenames, an Eircode and an IBAN are flagged."""
    for codename in _CODENAMES:
        assert content_findings("README.md", f"see {codename} notes\n"), codename
    assert content_findings("notes.md", f"account {_IBAN_TEXT}\n")
    assert content_findings("notes.md", f"address {_EIRCODE_TEXT}\n")
    # Ordinary public sample labels are not identifiers.
    assert content_findings("README.md", "Property A and Property B are fine\n") == []


def test_audit_repository_detects_a_tracked_codename(tmp_path):
    """A codename in a tracked file is reported end to end via git ls-files."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "notes.md").write_text(f"mentions {_CODENAMES[0]}\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "notes.md"], cwd=repo, check=True)

    findings = audit_repository(repo)
    assert any(path == "notes.md" for path, _reason in findings)


def test_current_repository_passes_the_public_audit():
    """The repository as shipped has no private path or identifier tracked."""
    repo_root = Path(__file__).resolve().parents[1]
    assert audit_repository(repo_root) == []
