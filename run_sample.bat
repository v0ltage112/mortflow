@echo off
setlocal
REM ---------------------------------------------------------------
REM run_sample.bat  -  Demo run using the bundled data_sample/ data.
REM Outputs go to out\ (git-ignored).
REM No local config needed - runs out-of-the-box on a fresh clone.
REM For runs on your own data, use run.bat instead.
REM ---------------------------------------------------------------
cd /d "%~dp0"

REM Shared bootstrap: venv, Python >= 3.11 check and pip install when needed.
call "%~dp0bootstrap.bat" || goto :err

REM --- Force the data dir to the bundled sample folder.
REM     This env var overrides paths.local.yaml so no local config is needed.
set "MORTGAGE_DATA_DIR=%~dp0data_sample"
set "MORTGAGE_OUT_DIR=%~dp0out"

for /f "delims=" %%i in ('python tools\_resolve.py data') do set "DATA_DIR=%%i"
for /f "delims=" %%i in ('python tools\_resolve.py out') do set "OUT_DIR=%%i"

REM --- Pipeline: baselines first, then the portfolio run, with a run record ---
python -m mortflow run --portfolio "%DATA_DIR%\portfolio.yaml" --out "%OUT_DIR%" || goto :err

echo.
echo Sample run complete.  Outputs in: "%OUT_DIR%"
if exist "%OUT_DIR%\start_here.html" start "" "%OUT_DIR%\start_here.html"
pause
exit /b 0

:err
echo.
echo *** ERROR: Run failed. See messages above. ***
pause
exit /b 1
