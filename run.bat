@echo off
setlocal
REM Run from the repo root so "src.paths" imports and repo-relative defaults work.
cd /d "%~dp0"

REM Shared bootstrap: venv, Python >= 3.11 check, pip install (see bootstrap.bat).
call "%~dp0bootstrap.bat" || goto :err

REM Clear stale environment overrides so Explorer-launched runs use the
REM machine-local paths.yaml config rather than an old OneDrive path.
set "MORTGAGE_DATA_DIR="
set "MORTGAGE_OUT_DIR="

REM --- Resolve data and output folders from the config layer ---
REM DATA_DIR / OUT_DIR honour CLI > env > paths.local.yaml > repo defaults.
for /f "delims=" %%i in ('python tools\_resolve.py data') do set "DATA_DIR=%%i"
for /f "delims=" %%i in ('python tools\_resolve.py out') do set "OUT_DIR=%%i"

REM Refuse to run against the bundled sample data: run_sample.bat is the
REM sample launcher. With no configured location DATA_DIR resolves to the
REM repo's data_sample folder, which would otherwise look like a real run.
if /i "%DATA_DIR%"=="%~dp0data_sample" (
  echo.
  echo No local data configured - mortflow would use the bundled sample data.
  echo Point it at your own data first:
  echo     python -m tools.setup_local --data "D:/path/to/mortgage_model/data" --out "D:/path/to/mortgage_model/out"
  echo or run run_sample.bat to use the bundled sample data.
  echo.
  pause
  exit /b 1
)

if not exist "%DATA_DIR%\portfolio.yaml" (
  echo.
  echo *** ERROR: "%DATA_DIR%\portfolio.yaml" not found.
  echo Point mortflow at your data folder with: python -m tools.setup_local
  echo.
  pause
  exit /b 1
)

REM --- Run the pipeline through the unified command: baselines first, then the
REM     portfolio run; tools.pipeline records the run under OUT_DIR\runs ---
python -m mortflow run --portfolio "%DATA_DIR%\portfolio.yaml" --out "%OUT_DIR%" || goto :err

echo.
echo All runs complete. See "%OUT_DIR%"
pause
exit /b 0

:err
echo.
echo *** ERROR: Run failed. See messages above. ***
pause
exit /b 1
