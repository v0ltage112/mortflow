# src/runlog.py
"""Run spine: run identity, manifest recording and the append-only run index.

Finance-readable summary
------------------------
Every pipeline run gets an identity (a run id) and a written record of what
happened: which stages ran and in what order, which properties each stage
covered, which files it read, which files it wrote (with a fingerprint of
each), how long it took, which code version produced it, and whether it
succeeded. That record answers "which run produced this workbook?" and "what
changed since the last run?". It is bookkeeping only: no modelled number is
computed or changed here.

Technical summary
-----------------
``new_run_id`` builds a sortable id (UTC timestamp plus a short random suffix);
``sha256_file`` and ``file_record`` fingerprint files; ``RunRecorder`` writes
``<out_root>/runs/<run_id>/manifest.json`` (rewritten as steps land) and, on
finish, appends one line to ``<out_root>/runs/index.jsonl``. Stdlib only:
hashlib, json, platform, secrets, subprocess, datetime, pathlib.

Determinism rule: run ids and timestamps live only in the manifest and the
index, never inside a locked CSV or workbook, so the golden master is
unaffected.
"""

from __future__ import annotations

import hashlib
import json
import platform
import secrets
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional

# Schema version of manifest.json. Bump when a field changes meaning.
MANIFEST_VERSION = 1

# Layout under the output root.
RUNS_DIRNAME = "runs"
MANIFEST_FILENAME = "manifest.json"
INDEX_FILENAME = "index.jsonl"

# Runtime packages whose versions shaped the run, recorded for the audit trail.
# Imported lazily through importlib.metadata so a missing package reads as None
# rather than stopping a run that does not need it.
_TRACKED_PACKAGES = ("pandas", "numpy", "PyYAML", "openpyxl")


def utc_now() -> datetime:
    """Return the current time as a timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    """Return an ISO-8601 UTC timestamp string with second precision."""
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def new_run_id(now: Optional[datetime] = None) -> str:
    """Return a new sortable run id: a UTC timestamp plus a short random suffix.

    Finance note: the id sorts chronologically because it begins with the UTC
    date and time, so the run history reads in the order runs happened. The
    random suffix keeps two runs started in the same second distinct.

    Technical note: format ``YYYYMMDDTHHMMSSZ-xxxxxx`` (six hex characters).
    """
    stamp = (now or utc_now()).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{secrets.token_hex(3)}"


def sha256_file(path) -> Optional[str]:
    """Return the SHA-256 hex digest of a file, or None when it is not a file.

    Finance note: the fingerprint is how the record proves two runs produced the
    same bytes for a workbook or CSV, without keeping a second copy of it.
    """
    candidate = Path(path)
    if not candidate.is_file():
        return None
    digest = hashlib.sha256()
    with candidate.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_record(path, root) -> Dict:
    """Return ``{"path", "sha256", "bytes"}`` for one file, relative to ``root``.

    The path is recorded relative to the output root when the file sits inside
    it (so a moved output folder still reads correctly), and as an absolute
    path otherwise (for inputs that live elsewhere).
    """
    candidate = Path(path)
    try:
        rel = candidate.resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        rel = candidate.as_posix()
    return {
        "path": rel,
        "sha256": sha256_file(candidate),
        "bytes": candidate.stat().st_size if candidate.is_file() else None,
    }


def file_records(paths: Iterable, root) -> List[Dict]:
    """Return a :func:`file_record` for every path that is an existing file."""
    return [file_record(p, root) for p in paths if Path(p).is_file()]


def _git_output(args) -> Optional[str]:
    """Run a read-only git command and return its stripped stdout, or None."""
    try:
        result = subprocess.run(["git", *args], check=False, capture_output=True, text=True)
    except Exception:
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def git_facts() -> Dict:
    """Return the repository commit, branch and dirty flag (None outside git)."""
    commit = _git_output(["rev-parse", "--short", "HEAD"])
    branch = _git_output(["rev-parse", "--abbrev-ref", "HEAD"])
    porcelain = _git_output(["status", "--porcelain"])
    return {
        "commit": commit,
        "branch": branch,
        "dirty": bool(porcelain) if porcelain is not None else None,
    }


def environment_facts() -> Dict:
    """Return the Python version and the pinned package versions behind a run."""
    packages: Dict[str, Optional[str]] = {}
    try:
        from importlib import metadata
        for name in _TRACKED_PACKAGES:
            try:
                packages[name] = metadata.version(name)
            except Exception:
                packages[name] = None
    except Exception:
        packages = {name: None for name in _TRACKED_PACKAGES}
    return {"python": platform.python_version(), "packages": packages}


# =====================================================================
# Manifest and index helpers
# =====================================================================


def runs_root(out_root) -> Path:
    """Return the folder that holds every run's manifest and the run index."""
    return Path(out_root) / RUNS_DIRNAME


def manifest_path(out_root, run_id: str) -> Path:
    """Return the manifest path for one run id."""
    return runs_root(out_root) / run_id / MANIFEST_FILENAME


def index_path(out_root) -> Path:
    """Return the append-only run index path."""
    return runs_root(out_root) / INDEX_FILENAME


def save_manifest(out_root, manifest: Dict) -> Path:
    """Write a manifest to ``<out_root>/runs/<run_id>/manifest.json``."""
    path = manifest_path(out_root, manifest["run_id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return path


def load_manifest(out_root, run_id: str) -> Dict:
    """Read one run's manifest back from disk."""
    return json.loads(manifest_path(out_root, run_id).read_text(encoding="utf-8"))


def append_index(out_root, entry: Dict) -> Path:
    """Append one run summary line to ``<out_root>/runs/index.jsonl``.

    The index is append-only: each finished run adds exactly one line, so the
    file is the run history in the order runs happened. A truncated last line
    from an interrupted write never affects earlier lines.
    """
    path = index_path(out_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\n")
    return path


def index_entry(manifest: Dict) -> Dict:
    """Return the one-line index summary for a finished manifest."""
    steps = manifest.get("steps") or []
    return {
        "run_id": manifest["run_id"],
        "run_name": manifest.get("run_name"),
        "started_at": manifest.get("started_at"),
        "finished_at": manifest.get("finished_at"),
        "duration_s": manifest.get("duration_s"),
        "status": manifest.get("status"),
        "git_commit": (manifest.get("git") or {}).get("commit"),
        "git_dirty": (manifest.get("git") or {}).get("dirty"),
        "step_count": len(steps),
        "failed_steps": sum(1 for step in steps if step.get("status") != "ok"),
        "manifest": f"{RUNS_DIRNAME}/{manifest['run_id']}/{MANIFEST_FILENAME}",
    }


# =====================================================================
# Recorder
# =====================================================================


class RunRecorder:
    """Record one pipeline run: its id, its steps, its manifest and its index line.

    Finance note: this is the run's logbook. Each stage the pipeline executes is
    written down as it happens (what it read, what it wrote, how long it took,
    whether it worked), so even a failed run leaves a truthful record. On finish
    the whole record is closed off and one summary line is added to the run
    index.

    Technical note: the manifest is written when the recorder opens and
    rewritten after every step, then finalised on ``finish``. Use it as a
    context manager so an unexpected exception still closes the record as
    failed.
    """

    def __init__(
        self,
        out_root,
        name: str = "pipeline",
        run_id: Optional[str] = None,
        args: Optional[Dict] = None,
    ):
        self.out_root = Path(out_root)
        self.run_id = run_id or new_run_id()
        self._started = utc_now()
        self.manifest: Dict = {
            "manifest_version": MANIFEST_VERSION,
            "run_id": self.run_id,
            "run_name": name,
            "started_at": iso(self._started),
            "finished_at": None,
            "duration_s": None,
            "status": "running",
            "git": git_facts(),
            "environment": environment_facts(),
            "args": dict(args or {}),
            "steps": [],
        }

    def add_step(
        self,
        name: str,
        *,
        stage: str,
        status: str = "ok",
        started_at: Optional[datetime] = None,
        duration_s: Optional[float] = None,
        targets: Iterable[str] = (),
        command: Optional[Iterable[str]] = None,
        inputs: Iterable[Dict] = (),
        outputs: Iterable[Dict] = (),
        detail: Optional[Dict] = None,
    ) -> Dict:
        """Append one executed step to the manifest and persist it.

        Steps are numbered in execution order (``seq`` starts at 1), so the
        manifest is the run's sequence of stages.
        """
        step = {
            "seq": len(self.manifest["steps"]) + 1,
            "name": name,
            "stage": stage,
            "status": status,
            "targets": list(targets),
            "command": list(command) if command is not None else None,
            "started_at": iso(started_at or utc_now()),
            "duration_s": None if duration_s is None else round(float(duration_s), 4),
            "inputs": list(inputs),
            "outputs": list(outputs),
            "detail": dict(detail or {}),
        }
        self.manifest["steps"].append(step)
        save_manifest(self.out_root, self.manifest)
        return step

    def finish(self, status: str = "ok") -> Path:
        """Close the run: stamp the finish time, write the manifest, index it."""
        finished = utc_now()
        self.manifest["finished_at"] = iso(finished)
        self.manifest["duration_s"] = round((finished - self._started).total_seconds(), 4)
        self.manifest["status"] = status
        path = save_manifest(self.out_root, self.manifest)
        append_index(self.out_root, index_entry(self.manifest))
        return path

    def __enter__(self) -> "RunRecorder":
        save_manifest(self.out_root, self.manifest)
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        # An unexpected exception still closes the record, as failed, so the
        # run index never silently loses a run that started.
        if exc_type is not None and self.manifest["status"] == "running":
            self.finish(status="failed")
        return False
