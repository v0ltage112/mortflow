@echo off
setlocal
REM ---------------------------------------------------------------
REM run_sample.bat  —  Demo run using the bundled data_sample/ data.
REM Outputs go to out\ (git-ignored).
REM No local config needed — runs out-of-the-box on a fresh clone.
REM For runs on your own data, use run.bat instead.
REM ---------------------------------------------------------------
cd /d "%~dp0"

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

pip install -r requirements.txt || goto :err

REM --- Force the data dir to the bundled sample folder.
REM     This env var overrides paths.local.yaml so no local config is needed.
set "MORTGAGE_DATA_DIR=%~dp0data_sample"
set "MORTGAGE_OUT_DIR=%~dp0out"

for /f "delims=" %%i in ('python tools\_resolve.py data') do set "DATA_DIR=%%i"
for /f "delims=" %%i in ('python tools\_resolve.py out') do set "OUT_DIR=%%i"

python -m tools.baseline --portfolio "%DATA_DIR%\portfolio.yaml" --out "%OUT_DIR%" || goto :err
python -m tools.portfolio --portfolio "%DATA_DIR%\portfolio.yaml" --out "%OUT_DIR%" || goto :err

echo.
echo Sample run complete.  Outputs in: "%OUT_DIR%"
pause
exit /b 0

:err
echo.
echo *** ERROR: Run failed. See messages above. ***
pause
exit /b 1