@echo off
setlocal
REM Run from the repo root so "src.paths" imports and repo-relative defaults work.
cd /d "%~dp0"

REM Create the virtual environment on first run.
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv
)
call ".venv\Scripts\activate.bat"

REM Python 3.11 or newer is required: the pinned dependencies (pandas 3, numpy 2)
REM have no wheels for 3.10, so pip would fail with a confusing message. Check
REM the venv interpreter so a stale 3.10 .venv is caught as well.
python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if errorlevel 1 (
  echo.
  echo *** ERROR: Python 3.11 or newer is required. This interpreter is:
  python --version
  echo Delete the .venv folder, install Python 3.11 or newer, then run this again.
  echo.
  pause
  exit /b 1
)

REM Install dependencies before resolving config (the resolver imports src.paths).
pip install -r requirements.txt || goto :err

REM Clear stale environment overrides so Explorer-launched runs use the
REM machine-local paths.yaml config rather than an old OneDrive path.
set "MORTGAGE_DATA_DIR="
set "MORTGAGE_OUT_DIR="

REM --- Resolve data and output folders from the Phase 2 config layer ---
REM DATA_DIR / OUT_DIR honour CLI > env > paths.local.yaml > repo defaults.
for /f "delims=" %%i in ('python tools\_resolve.py data') do set "DATA_DIR=%%i"
for /f "delims=" %%i in ('python tools\_resolve.py out') do set "OUT_DIR=%%i"

REM --- Phase S0: build frozen baselines (contract + as-of) ---
python -m tools.baseline --portfolio "%DATA_DIR%\portfolio.yaml" --out "%OUT_DIR%" || goto :err

REM --- Regular portfolio run (XLSX + CSVs + summary) ---
python -m tools.portfolio --portfolio "%DATA_DIR%\portfolio.yaml" --out "%OUT_DIR%" || goto :err

echo.
echo All runs complete. See "%OUT_DIR%"
pause
exit /b 0

:err
echo.
echo *** ERROR: Run failed. See messages above. ***
pause
exit /b 1