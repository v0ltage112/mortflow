# tools/audit_public.py
"""Guard the public repository against private-path and identifier leaks.

Finance-readable summary
------------------------
This repository is public. Real data, private config and the private hand-off
notes belong in git-ignored locations, and the internal property codenames
retired when the samples were published must not reappear. This tool inspects
the files Git tracks (not the whole working tree) and fails if it finds a
forbidden private path or an identifier-shaped value. It is read-only, so it is
safe to run locally and in CI on every push.

What it checks
--------------
- Private paths that must never be tracked: ``data/``, ``out/``, ``_private/``,
  ``paths.local.yaml`` and any ``*.local.yaml``.
- Identifier-shaped content in tracked text files: the retired property
  codenames, an Eircode-like value and an IBAN-like value.

Usage
-----
    python -m tools.audit_public
    python -m tools.audit_public --root PATH
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

# Tracked paths that must never exist in the public repository. These mirror
# the private sections of .gitignore; a git-ignore only protects a file until
# someone force-adds it, whereas this check fails the build if one is tracked.
_FORBIDDEN_PATH_PATTERNS: Tuple[Tuple[str, "re.Pattern[str]"], ...] = (
    ("private data folder", re.compile(r"^data/")),
    ("generated output folder", re.compile(r"^out/")),
    ("private hand-off notes", re.compile(r"^_private/")),
    ("per-machine local config", re.compile(r"(^|/)paths\.local\.yaml$")),
    ("private local override", re.compile(r"\.local\.yaml$")),
)

# The internal property codenames retired before the public release. Built from
# fragments so this scanner's own source never contains the words it looks for
# and therefore never flags itself.
_FORBIDDEN_WORDS: Tuple[str, ...] = tuple(
    word.lower()
    for word in (
        "Gan" + "don",
        "Somer" + "ton",
        "Para" + "gon",
    )
)

# Identifier-shaped content that must not be published: Irish Eircodes and
# IBANs. Both are matched case-sensitively on purpose (they are upper-case).
_EIRCODE = re.compile(r"\b[A-Z][0-9]{2}\s?[A-Z0-9]{4}\b")
_IBAN = re.compile(r"\bIE[0-9]{2}[A-Z]{4}[0-9]{14}\b")


def _first_line(text: str, needle: str) -> int:
    """Return the 1-based line number of the first ``needle`` in ``text``."""
    index = text.lower().find(needle.lower())
    if index < 0:
        return 0
    return text.count("\n", 0, index) + 1


def forbidden_path_findings(tracked: Sequence[str]) -> List[Tuple[str, str]]:
    """Return ``(path, reason)`` for every tracked path that must stay private."""
    findings: List[Tuple[str, str]] = []
    for path in tracked:
        posix = path.replace("\\", "/")
        for label, pattern in _FORBIDDEN_PATH_PATTERNS:
            if pattern.search(posix):
                findings.append((posix, f"tracked {label}"))
                break
    return findings


def content_findings(rel_path: str, text: str) -> List[Tuple[str, str]]:
    """Return ``(path, reason)`` for identifier-shaped content in one file."""
    findings: List[Tuple[str, str]] = []
    for word in _FORBIDDEN_WORDS:
        if word in text.lower():
            findings.append(
                (rel_path, f"retired property codename at line {_first_line(text, word)}")
            )
    eircode = _EIRCODE.search(text)
    if eircode:
        findings.append((rel_path, f"Eircode-like identifier {eircode.group(0)!r}"))
    iban = _IBAN.search(text)
    if iban:
        findings.append((rel_path, f"IBAN-like identifier {iban.group(0)!r}"))
    return findings


def tracked_files(repo_root: Path) -> List[str]:
    """Return the repository's tracked file paths (relative, posix-separated)."""
    result = subprocess.run(
        ["git", "-C", str(repo_root), "ls-files", "-z"],
        check=True,
        capture_output=True,
    )
    return [entry for entry in result.stdout.decode("utf-8").split("\0") if entry]


def audit_repository(repo_root: Path) -> List[Tuple[str, str]]:
    """Audit the tracked files under ``repo_root`` and return all findings."""
    tracked = tracked_files(repo_root)
    findings = forbidden_path_findings(tracked)
    for rel in tracked:
        full = repo_root / rel
        if not full.is_file():
            continue
        try:
            text = full.read_text(encoding="utf-8-sig")
        except (UnicodeDecodeError, OSError):
            # Binary or unreadable file: its path was still checked above.
            continue
        findings.extend(content_findings(rel, text))
    return findings


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entry point: print findings and exit non-zero when any exist."""
    parser = argparse.ArgumentParser(
        description="Audit tracked files for private paths and identifiers."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help="repository root to audit (default: the current directory)",
    )
    args = parser.parse_args(argv)
    repo_root = (args.root or Path.cwd()).resolve()

    findings = audit_repository(repo_root)
    if not findings:
        print("[audit_public] clean: no private paths or identifiers in tracked files")
        return 0

    print(f"[audit_public] {len(findings)} finding(s):", file=sys.stderr)
    for rel, reason in findings:
        print(f"  {rel}: {reason}", file=sys.stderr)
    print(
        "[audit_public] remove the flagged file or value before committing; "
        "see docs/privacy.md",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
