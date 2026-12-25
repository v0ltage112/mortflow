@echo off
REM Shared bootstrap for run.bat and run_sample.bat: create/activate the venv,
REM check Python 3.11 or newer, and install the pinned runtime dependencies.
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

REM Skip the install when requirements.txt is unchanged since the last install
REM (saves several seconds on every launch); install again when it changes.
if exist ".venv\.requirements.installed" (
  fc /b requirements.txt ".venv\.requirements.installed" >nul 2>&1
  if not errorlevel 1 goto :ready
)
pip install -r requirements.txt || exit /b 1
copy /y requirements.txt ".venv\.requirements.installed" >nul
:ready
exit /b 0
