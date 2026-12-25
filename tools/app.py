# tools/app.py
"""Local one-window app: ``python -m mortflow app``.

Finance-readable summary
------------------------
Starts a tiny web server on this machine only (127.0.0.1, never the network),
opens a window (an Edge/Chrome app window when one is installed, else your
usual browser) and shows one page: your folders, the Excel workbook helper, a
Check button, a Run button with live progress, the plain-English results and a
list of every schedule file with Open and Copy path buttons. Nothing is hosted
anywhere; close the window or press Ctrl+C to stop.

Technical summary
-----------------
Stdlib ``ThreadingHTTPServer`` + ``BaseHTTPRequestHandler`` only; no third-party
web dependency. JSON endpoints: GET /api/status, /api/results, /api/run/status;
POST /api/setup, /api/workbook-template, /api/check, /api/run (starts a
background job), /api/run/stop, /api/open. GET / serves ``tools/app_page.html``;
GET /results/<path> serves files under the output folder only (resolved-path
containment check). Every action reuses the existing tools (setup_local, doctor,
workbook, pipeline), so the app adds no business logic and no number can differ
from a normal run.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import mimetypes
import os
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from urllib.parse import unquote

# Make the repo root importable when run as `python tools/app.py`.
_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import yaml  # noqa: E402

from src.paths import (  # noqa: E402
    BASELINE_DIRNAME,
    PORTFOLIO_OUT_DIRNAME,
    resolve_data_dir_with_source,
    resolve_out_dir_with_source,
)
from tools import doctor, setup_local  # noqa: E402
from tools.open_results import _open_path  # noqa: E402

PAGE_FILE = Path(__file__).resolve().parent / "app_page.html"
XLSX_NAME = "mortflow.xlsx"
_SAMPLE_DATA_DIR = (_REPO_ROOT / "data_sample").resolve()


# ------------------------------ app actions -----------------------------------

def _status() -> Dict[str, Any]:
    """Return the folder wiring, workbook presence and property names."""
    data_dir, data_source = resolve_data_dir_with_source()
    out_dir, out_source = resolve_out_dir_with_source()
    portfolio = data_dir / "portfolio.yaml"
    properties = []
    if portfolio.is_file():
        try:
            raw = yaml.safe_load(portfolio.read_text(encoding="utf-8")) or {}
            properties = [
                str(p.get("name")) for p in raw.get("properties", []) if isinstance(p, dict)
            ]
        except yaml.YAMLError:
            properties = []
    workbook = data_dir / XLSX_NAME
    page = out_dir / "start_here.html"
    results_ready = page.is_file()
    workbook_newer = bool(
        workbook.is_file()
        and results_ready
        and workbook.stat().st_mtime > page.stat().st_mtime
    )
    return {
        "data_folder": str(data_dir),
        "data_source": data_source,
        "out_folder": str(out_dir),
        "out_source": out_source,
        "is_sample": data_dir.resolve() == _SAMPLE_DATA_DIR,
        "portfolio_exists": portfolio.is_file(),
        "workbook_exists": workbook.is_file(),
        "results_ready": results_ready,
        "workbook_newer_than_results": workbook_newer,
        "out_exists": out_dir.is_dir(),
        "properties": properties,
    }


def _check() -> Dict[str, Any]:
    """Run the doctor over every portfolio entry and return a JSON report."""
    data_dir, _ = resolve_data_dir_with_source()
    portfolio = data_dir / "portfolio.yaml"
    if not portfolio.is_file():
        return {
            "ok": False, "missing_portfolio": True, "errors": 1, "warnings": 0,
            "properties": [],
        }
    try:
        raw = yaml.safe_load(portfolio.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        return {
            "ok": False, "missing_portfolio": False, "errors": 1, "warnings": 0,
            "properties": [], "detail": f"portfolio.yaml could not be read: {exc}",
        }
    entries = [e for e in raw.get("properties", []) if isinstance(e, dict)]
    report: Dict[str, Any] = {"ok": True, "errors": 0, "warnings": 0, "properties": []}
    for entry in entries:
        result = doctor.check_property(portfolio, entry)
        if not result.enabled:
            state = "disabled"
        elif result.errors:
            state = "problem"
        elif result.warnings:
            state = "warning"
        else:
            state = "ok"
        report["errors"] += len(result.errors)
        report["warnings"] += len(result.warnings)
        report["properties"].append({
            "name": result.name, "kind": result.kind, "state": state,
            "lines": result.lines, "errors": result.errors,
            "warnings": result.warnings, "notes": result.notes,
        })
    report["ok"] = report["errors"] == 0
    return report


def _setup(data: str, out: str) -> Dict[str, Any]:
    """Save the data/out folders through the existing setup tool."""
    out_buffer, err_buffer = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(out_buffer), contextlib.redirect_stderr(err_buffer):
            code = setup_local.configure(Path(data).expanduser(), Path(out).expanduser())
    except Exception as exc:  # bad path text or permission trouble: report, do not crash
        return {"ok": False, "detail": str(exc)}
    detail = (out_buffer.getvalue() + err_buffer.getvalue()).strip()
    return {"ok": code == 0, "detail": detail}


def _workbook_template(force: bool = False) -> Dict[str, Any]:
    """Write mortflow.xlsx into the configured data folder."""
    data_dir, _ = resolve_data_dir_with_source()
    if data_dir.resolve() == _SAMPLE_DATA_DIR:
        return {
            "ok": False,
            "detail": "Set up your own data folder first; the bundled sample folder is kept clean.",
        }
    target = data_dir / XLSX_NAME
    if target.exists() and not force:
        return {"ok": False, "detail": f"{target.name} already exists in {data_dir}"}
    from tools import workbook

    workbook.write_template(target)
    return {"ok": True, "detail": f"wrote {target}"}


# ------------------------------ run job ---------------------------------------

_JOB_LOCK = threading.Lock()
_JOB: Dict[str, Any] = {
    "running": False, "ok": None, "returncode": None, "log": "",
    "stopped": False, "started": None, "process": None, "error": None,
}
_MAX_LOG_LINES = 2000


def _job_status() -> Dict[str, Any]:
    """Return the current (or last) run job: state, elapsed time and log tail."""
    with _JOB_LOCK:
        elapsed = time.time() - _JOB["started"] if _JOB["started"] else 0.0
        payload: Dict[str, Any] = {
            "running": _JOB["running"],
            "ok": _JOB["ok"],
            "returncode": _JOB["returncode"],
            "stopped": _JOB["stopped"],
            "elapsed": round(elapsed, 1),
            "log": _JOB["log"][-20000:],
        }
        if _JOB.get("error"):
            payload["error"] = _JOB["error"]
        return payload


def _start_run(dry_run: bool = False) -> Dict[str, Any]:
    """Start the pipeline as a background job; one run at a time."""
    with _JOB_LOCK:
        if _JOB["running"]:
            return {"started": False, "detail": "A run is already going."}
        _JOB.update({
            "running": True, "ok": None, "returncode": None, "log": "",
            "stopped": False, "started": time.time(), "process": None, "error": None,
        })
    command = [sys.executable, "-m", "tools.pipeline"]
    if dry_run:
        command.append("--dry-run")
    threading.Thread(target=_run_job, args=(command,), daemon=True).start()
    return {"started": True}


def _run_job(command: List[str]) -> None:
    """Run the pipeline child, stream its output into the job log, record result."""
    try:
        process = subprocess.Popen(
            command, cwd=str(_REPO_ROOT), stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, bufsize=1,
        )
        with _JOB_LOCK:
            _JOB["process"] = process
        lines: List[str] = []
        assert process.stdout is not None
        for line in process.stdout:
            lines.append(line)
            if len(lines) > _MAX_LOG_LINES:
                lines = lines[-_MAX_LOG_LINES:]
            with _JOB_LOCK:
                _JOB["log"] = "".join(lines)
        code = process.wait()
        with _JOB_LOCK:
            _JOB.update({
                "running": False, "returncode": code,
                "ok": code == 0 and not _JOB["stopped"], "process": None,
            })
    except Exception as exc:  # spawn trouble: report through the job, not a 500
        with _JOB_LOCK:
            _JOB.update({
                "running": False, "ok": False, "returncode": -1,
                "process": None, "error": str(exc),
            })


def _terminate_process(process: subprocess.Popen) -> None:
    """Stop the job and any stage tools it started (process tree on Windows)."""
    if sys.platform.startswith("win"):
        subprocess.run(
            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
            capture_output=True, check=False,
        )
        return
    process.terminate()


def _stop_run() -> Dict[str, Any]:
    """Ask the running job's process to stop (the app's Stop button)."""
    with _JOB_LOCK:
        process = _JOB.get("process")
        if not _JOB["running"] or process is None:
            return {"ok": False, "detail": "No run is going."}
        _JOB["stopped"] = True
    try:
        _terminate_process(process)
    except OSError:
        pass
    return {"ok": True}


def _resolve_out_file(rel: str, out_dir: Path) -> Optional[Path]:
    """Resolve a path inside the output folder; None when it escapes it."""
    target = (out_dir / unquote(rel).lstrip("/")).resolve()
    try:
        target.relative_to(out_dir.resolve())
    except ValueError:
        return None
    return target


def _reveal_path(path: Path) -> None:
    """Show a file in the system file manager (Explorer selects it on Windows)."""
    path = Path(path)
    if sys.platform.startswith("win"):
        subprocess.Popen(["explorer", "/select,", str(path)])
        return
    _open_path(path.parent)


def _open_target(target: str, rel_path: str = "") -> Dict[str, Any]:
    """Open a folder, workbook, results page or one result file on this PC."""
    data_dir, _ = resolve_data_dir_with_source()
    out_dir, _ = resolve_out_dir_with_source()
    targets = {
        "data": data_dir,
        "out": out_dir,
        "workbook": data_dir / XLSX_NAME,
        "results": out_dir / "start_here.html",
    }
    if target in ("result", "result-folder"):
        if not rel_path:
            return {"ok": False, "detail": "no file given"}
        resolved = _resolve_out_file(rel_path, out_dir)
        if resolved is None:
            return {"ok": False, "detail": "outside the results folder"}
        if not resolved.exists():
            return {"ok": False, "detail": f"{rel_path} does not exist yet"}
        try:
            if target == "result":
                _open_path(resolved)
            else:
                _reveal_path(resolved)
        except Exception as exc:  # OS opener trouble: report, do not crash
            return {"ok": False, "detail": str(exc)}
        return {"ok": True, "detail": f"opened {resolved}"}
    path = targets.get(target)
    if path is None:
        return {"ok": False, "detail": f"unknown target {target!r}"}
    if not path.exists():
        return {"ok": False, "detail": f"{path} does not exist yet"}
    try:
        _open_path(path)
    except Exception as exc:  # OS opener trouble: report, do not crash the server
        return {"ok": False, "detail": str(exc)}
    return {"ok": True, "detail": f"opened {path}"}


# ------------------------------ results listing -------------------------------

_RESULT_LABELS = {
    "portfolio_summary.xlsx": "Portfolio summary workbook",
    "portfolio_summary.csv": "Totals by property",
    "portfolio_totals_by_currency.csv": "Totals by currency",
    "portfolio_baseline_kpis.xlsx": "Portfolio baseline KPIs",
    "schedule_monthly.csv": "Monthly schedule (CSV)",
    "reconcile.csv": "Bank check (CSV)",
    "events_daily.csv": "Daily events (CSV)",
    "tax_year.csv": "Tax by year (CSV)",
    "tax_audit.csv": "Tax audit (CSV)",
    "baseline_monthly.csv": "Baseline monthly schedule (CSV)",
    "baseline_reconcile.csv": "Baseline bank check (CSV)",
    "baseline_events_daily.csv": "Baseline daily events (CSV)",
    "baseline_kpis.xlsx": "Baseline KPIs workbook",
}


def _pretty_folder(name: str) -> str:
    """Turn a folder slug like 'excel-flat' into 'Excel Flat'."""
    return name.replace("_", " ").replace("-", " ").strip().title() or name


def _label_for(filename: str) -> str:
    """Return the plain-English label for one generated file."""
    lower = filename.lower()
    if lower in _RESULT_LABELS:
        return _RESULT_LABELS[lower]
    if lower.endswith("_model.xlsx"):
        stem = lower[: -len("_model.xlsx")]
        if stem.startswith("baseline"):
            return "Baseline model workbook"
        return "Model workbook (all schedules)"
    if lower.endswith("_valuation.xlsx"):
        return "Valuation workbook"
    return _pretty_folder(filename.rsplit(".", 1)[0])


def _folder_display_names(data_dir: Path) -> Dict[str, str]:
    """Map output folder names to the property names in portfolio.yaml."""
    names: Dict[str, str] = {}
    portfolio = data_dir / "portfolio.yaml"
    if not portfolio.is_file():
        return names
    try:
        raw = yaml.safe_load(portfolio.read_text(encoding="utf-8")) or {}
    except (yaml.YAMLError, OSError):
        return names
    for entry in raw.get("properties", []):
        if not isinstance(entry, dict) or not entry.get("name"):
            continue
        folder = entry.get("out_dir")
        if not folder and entry.get("inputs"):
            folder = Path(str(entry["inputs"])).parent.name
        if folder:
            names[Path(str(folder)).name] = str(entry["name"])
    return names


def _result_entry(path: Path, out_dir: Path) -> Dict[str, Any]:
    """Describe one output file for the Files list (label, web path, copy path)."""
    return {
        "label": _label_for(path.name),
        "path": path.relative_to(out_dir).as_posix(),
        "abs": str(path.resolve()),
        "kind": "workbook" if path.suffix.lower() == ".xlsx" else "table",
    }


def _sort_results(paths: List[Path], out_dir: Path) -> List[Path]:
    """Order main outputs first (workbooks, then CSVs), baseline files last."""
    def key(p: Path) -> tuple:
        try:
            rel = p.resolve().relative_to(out_dir.resolve()).parts
        except ValueError:
            rel = p.parts
        is_baseline = BASELINE_DIRNAME in rel or "baseline" in p.name.lower()
        return (is_baseline, p.suffix.lower() != ".xlsx", str(p).lower())

    return sorted(paths, key=key)


def _results() -> Dict[str, Any]:
    """List generated files: Portfolio (portfolio/) first, then one group per property."""
    data_dir, _ = resolve_data_dir_with_source()
    out_dir, _ = resolve_out_dir_with_source()
    names = _folder_display_names(data_dir)
    groups: List[Dict[str, Any]] = []
    portfolio_root = out_dir / PORTFOLIO_OUT_DIRNAME
    if portfolio_root.is_dir():
        portfolio_files = [
            p for p in portfolio_root.rglob("*")
            if p.is_file() and p.suffix.lower() in {".xlsx", ".csv"}
        ]
        if portfolio_files:
            groups.append({
                "name": "Portfolio",
                "folder": PORTFOLIO_OUT_DIRNAME,
                "files": [
                    _result_entry(p, out_dir)
                    for p in _sort_results(portfolio_files, out_dir)
                ],
            })
    if out_dir.is_dir():
        for folder in sorted(out_dir.iterdir()):
            if (
                not folder.is_dir()
                or folder.name in {"runs", "csv", PORTFOLIO_OUT_DIRNAME}
                or folder.name.startswith(".")
            ):
                continue
            files = [
                p for p in folder.rglob("*")
                if p.is_file() and p.suffix.lower() in {".xlsx", ".csv"}
            ]
            if not files:
                continue
            groups.append({
                "name": names.get(folder.name, _pretty_folder(folder.name)),
                "folder": folder.name,
                "files": [
                    _result_entry(p, out_dir)
                    for p in _sort_results(files, out_dir)
                ],
            })
    return {
        "ready": (out_dir / "start_here.html").is_file(),
        "groups": groups,
    }


# ------------------------------ window launcher -------------------------------

def _window_command(browser: str, url: str) -> List[str]:
    """Browser arguments that open ``url`` in a chrome-less app window."""
    return [browser, f"--app={url}", "--window-size=1200,920"]


def _find_app_browser() -> Optional[str]:
    """Return an Edge/Chrome executable for app-window mode, or None."""
    override = os.environ.get("MORTGAGE_APP_BROWSER")
    if override:
        return override if Path(override).is_file() else None
    candidates: List[Path] = []
    if sys.platform.startswith("win"):
        for env in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            base = os.environ.get(env)
            if base:
                candidates += [
                    Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
                    Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe",
                    Path(base) / "Opera" / "opera.exe",
                    Path(base) / "Programs" / "Opera" / "opera.exe",
                ]
    elif sys.platform == "darwin":
        candidates += [
            Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
        ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    if sys.platform.startswith("win"):
        # Some installs keep the executable only inside a versioned folder.
        for env, rel, exe in (
            ("ProgramFiles(x86)", "Microsoft/Edge/Application", "msedge.exe"),
            ("ProgramFiles", "Microsoft/Edge/Application", "msedge.exe"),
            ("LOCALAPPDATA", "Microsoft/Edge/Application", "msedge.exe"),
            ("ProgramFiles", "Google/Chrome/Application", "chrome.exe"),
            ("ProgramFiles(x86)", "Google/Chrome/Application", "chrome.exe"),
            ("LOCALAPPDATA", "Google/Chrome/Application", "chrome.exe"),
            ("LOCALAPPDATA", "Programs/Opera", "opera.exe"),
            ("ProgramFiles", "Opera", "opera.exe"),
            ("ProgramFiles(x86)", "Opera", "opera.exe"),
        ):
            base = os.environ.get(env)
            if not base:
                continue
            versioned = sorted(
                (Path(base) / rel).glob(f"*/{exe}"),
                key=lambda p: p.stat().st_mtime, reverse=True,
            )
            if versioned:
                return str(versioned[0])
    for name in ("google-chrome", "chromium", "msedge"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _open_app_window(url: str) -> bool:
    """Open the app in a chrome-less window; False when no Chromium is found."""
    browser = _find_app_browser()
    if not browser:
        return False
    try:
        subprocess.Popen(
            _window_command(browser, url),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except OSError:
        return False
    return True


# ------------------------------ HTTP layer ------------------------------------

class AppHandler(BaseHTTPRequestHandler):
    """Serve the page, the JSON endpoints and files under the output folder."""

    server_version = "mortflow-app"

    def log_message(self, fmt, *args):  # keep the console quiet
        return

    def _send(self, code: int, body: bytes,
              content_type: str = "application/json; charset=utf-8") -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, payload: Dict[str, Any]) -> None:
        self._send(code, json.dumps(payload).encode("utf-8"))

    def _body(self) -> Dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return {}
        if length <= 0 or length > 65536:
            return {}
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}
        return payload if isinstance(payload, dict) else {}

    def do_GET(self) -> None:  # noqa: N802 - http.server API name
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            self._send(200, PAGE_FILE.read_bytes(), "text/html; charset=utf-8")
            return
        if path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
            return
        if path == "/api/status":
            self._json(200, _status())
            return
        if path == "/api/results":
            self._json(200, _results())
            return
        if path == "/api/run/status":
            self._json(200, _job_status())
            return
        if path.startswith("/results/"):
            self._serve_result(path[len("/results/"):])
            return
        self._json(404, {"ok": False, "detail": "not found"})

    def _serve_result(self, rel: str) -> None:
        out_dir, _ = resolve_out_dir_with_source()
        target = _resolve_out_file(rel, out_dir)
        if target is None:
            self._json(403, {"ok": False, "detail": "outside the results folder"})
            return
        if not target.is_file():
            self._json(404, {"ok": False, "detail": "file not found"})
            return
        suffix = target.suffix.lower()
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if suffix in {".html", ".htm"}:
            ctype = "text/html; charset=utf-8"
        elif suffix == ".csv":
            ctype = "text/csv; charset=utf-8"
        self._send(200, target.read_bytes(), ctype)

    def do_POST(self) -> None:  # noqa: N802 - http.server API name
        path = self.path.split("?", 1)[0]
        body = self._body()
        if path == "/api/setup":
            self._json(200, _setup(str(body.get("data", "")), str(body.get("out", ""))))
            return
        if path == "/api/check":
            self._json(200, _check())
            return
        if path == "/api/workbook-template":
            self._json(200, _workbook_template(bool(body.get("force"))))
            return
        if path == "/api/run":
            self._json(200, _start_run(bool(body.get("dry_run"))))
            return
        if path == "/api/run/stop":
            self._json(200, _stop_run())
            return
        if path == "/api/open":
            self._json(200, _open_target(
                str(body.get("target", "")), str(body.get("path", ""))
            ))
            return
        self._json(404, {"ok": False, "detail": "not found"})


def create_server(port: int = 0) -> Tuple[ThreadingHTTPServer, str]:
    """Create the local-only server (127.0.0.1) and return (server, url)."""
    server = ThreadingHTTPServer(("127.0.0.1", port), AppHandler)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    return server, url


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entry point: start the local app and open the browser."""
    parser = argparse.ArgumentParser(
        prog="python -m mortflow app",
        description="Local one-window app for mortflow (runs on 127.0.0.1 only).",
    )
    parser.add_argument("--port", type=int, default=0, help="Port (default: any free port)")
    parser.add_argument(
        "--browser", action="store_true",
        help="Open a normal browser tab instead of an app window",
    )
    parser.add_argument(
        "--no-browser", action="store_true", help="Do not open a window"
    )
    args = parser.parse_args(argv)
    server, url = create_server(args.port)
    print(f"[mortflow app] running at {url}  (press Ctrl+C to stop)")
    if not args.no_browser:
        def _launch() -> None:
            if args.browser or not _open_app_window(url):
                webbrowser.open(url)

        threading.Timer(0.4, _launch).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[mortflow app] stopped")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


