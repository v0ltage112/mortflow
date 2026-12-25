# tools/app.py
"""Local one-window app: ``python -m mortflow app``.

Finance-readable summary
------------------------
Starts a tiny web server on this machine only (127.0.0.1, never the network),
opens your normal browser, and shows one page with: your folders, the Excel
workbook helper, a Check button, a Run button and the plain-English results.
Nothing is hosted anywhere; close the command window or press Ctrl+C to stop.

Technical summary
-----------------
Stdlib ``ThreadingHTTPServer`` + ``BaseHTTPRequestHandler`` only; no third-party
web dependency. JSON endpoints: GET /api/status; POST /api/setup,
/api/workbook-template, /api/check, /api/run, /api/open. GET / serves
``tools/app_page.html``; GET /results/<path> serves files under the output
folder only (resolved-path containment check). Every action reuses the existing
tools (setup_local, doctor, workbook, pipeline), so the app adds no business
logic and no number can differ from a normal run.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import mimetypes
import subprocess
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Sequence, Tuple
from urllib.parse import unquote

# Make the repo root importable when run as `python tools/app.py`.
_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import yaml  # noqa: E402

from src.paths import resolve_data_dir_with_source, resolve_out_dir_with_source  # noqa: E402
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
    return {
        "data_folder": str(data_dir),
        "data_source": data_source,
        "out_folder": str(out_dir),
        "out_source": out_source,
        "is_sample": data_dir.resolve() == _SAMPLE_DATA_DIR,
        "portfolio_exists": portfolio.is_file(),
        "workbook_exists": (data_dir / XLSX_NAME).is_file(),
        "results_ready": (out_dir / "start_here.html").is_file(),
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


def _run(dry_run: bool = False) -> Dict[str, Any]:
    """Run the pipeline as a child process and return its exit code and log."""
    command = [sys.executable, "-m", "tools.pipeline"]
    if dry_run:
        command.append("--dry-run")
    result = subprocess.run(
        command, cwd=str(_REPO_ROOT), capture_output=True, text=True, timeout=900
    )
    log = (result.stdout or "") + (result.stderr or "")
    return {
        "ok": result.returncode == 0,
        "returncode": result.returncode,
        "log": log[-6000:],
    }


def _open_target(target: str) -> Dict[str, Any]:
    """Open the data folder, output folder, workbook or results page on this PC."""
    data_dir, _ = resolve_data_dir_with_source()
    out_dir, _ = resolve_out_dir_with_source()
    targets = {
        "data": data_dir,
        "out": out_dir,
        "workbook": data_dir / XLSX_NAME,
        "results": out_dir / "start_here.html",
    }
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
        if path == "/api/status":
            self._json(200, _status())
            return
        if path.startswith("/results/"):
            self._serve_result(path[len("/results/"):])
            return
        self._json(404, {"ok": False, "detail": "not found"})

    def _serve_result(self, rel: str) -> None:
        out_dir, _ = resolve_out_dir_with_source()
        target = (out_dir / unquote(rel).lstrip("/")).resolve()
        try:
            target.relative_to(out_dir.resolve())
        except ValueError:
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
            self._json(200, _run(bool(body.get("dry_run"))))
            return
        if path == "/api/open":
            self._json(200, _open_target(str(body.get("target", ""))))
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
    parser.add_argument("--no-browser", action="store_true", help="Do not open a browser")
    args = parser.parse_args(argv)
    server, url = create_server(args.port)
    print(f"[mortflow app] running at {url}  (press Ctrl+C to stop)")
    if not args.no_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[mortflow app] stopped")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


