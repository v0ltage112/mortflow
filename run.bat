@echo off
setlocal
title mortflow
cd /d "%~dp0"
REM ---------------------------------------------------------------
REM run.bat  -  update everything from your latest data.
REM
REM Double-click: checks your files, rebuilds every property from the
REM configured data folder, shows what was updated, opens the summary
REM page, then waits so the window stays open.
REM
REM Optional commands:  run.bat check | open | setup | app | menu
REM ---------------------------------------------------------------

call "%~dp0bootstrap.bat" || goto :err
set "MORTGAGE_DATA_DIR="
set "MORTGAGE_OUT_DIR="

for /f "delims=" %%i in ('python tools\_resolve.py data') do set "DATA_DIR=%%i"
for /f "delims=" %%i in ('python tools\_resolve.py out') do set "OUT_DIR=%%i"
if not exist "%OUT_DIR%" mkdir "%OUT_DIR%" >nul 2>&1

if /i "%~1"=="check" goto :check
if /i "%~1"=="open" goto :open
if /i "%~1"=="setup" goto :setup
if /i "%~1"=="app" goto :app
if /i "%~1"=="menu" goto :menu
goto :run

:run
if /i "%DATA_DIR%"=="%~dp0data_sample" (
  echo.
  echo No local data configured - mortflow would use the bundled sample data.
  echo Point it at your own data first with:  run.bat setup
  echo For the bundled sample, run run_sample.bat instead.
  goto :end_pause
)
if not exist "%DATA_DIR%\portfolio.yaml" (
  echo.
  echo portfolio.yaml not found in "%DATA_DIR%".
  echo Point mortflow at your data folder with:  run.bat setup
  goto :end_pause
)
echo.
echo ==================================================
echo   mortflow - updating everything from your latest data
echo ==================================================
echo   Data folder: %DATA_DIR%
echo   Results:     %OUT_DIR%
echo.
echo Step 1 of 2: checking your files...
python -m mortflow check
if errorlevel 1 goto :err
echo.
echo Step 2 of 2: rebuilding every property from your data...
echo This can take a minute - the lines below are the work happening.
echo.
python -m mortflow run --portfolio "%DATA_DIR%\portfolio.yaml" --out "%OUT_DIR%"
if errorlevel 1 goto :err
echo.
if exist "%OUT_DIR%\start_here.html" (
  echo Opening the summary page...
  start "" "%OUT_DIR%\start_here.html"
)
goto :end_pause

:check
python -m mortflow check
goto :end_pause

:open
if exist "%OUT_DIR%\start_here.html" (
  start "" "%OUT_DIR%\start_here.html"
) else (
  echo Nothing to open yet. Run run.bat first.
)
goto :end_pause

:setup
python -m mortflow setup
goto :end_pause

:app
python -m mortflow app
goto :end_pause

:menu
echo.
echo ==================================================
echo   mortflow
echo ==================================================
echo   Data folder: %DATA_DIR%
echo   Out folder:  %OUT_DIR%
echo.
echo   1. Check my files
echo   2. Update everything      (same as double-clicking run.bat)
echo   3. Open the last summary
echo   4. Set up my data folder
echo   5. Open the one-window app
echo   6. Exit
echo.
set "choice="
set /p "choice=Type a number and press Enter: "
if not defined choice goto :end_pause
if "%choice%"=="1" goto :check
if "%choice%"=="2" goto :run
if "%choice%"=="3" goto :open
if "%choice%"=="4" goto :setup
if "%choice%"=="5" goto :app
if "%choice%"=="6" goto :end_pause
echo Please type a number from 1 to 6.
goto :menu

:end_pause
echo.
echo --------------------------------------------------
echo Press any key to close this window...
pause >nul
exit /b 0

:err
echo.
echo *** Something went wrong. The messages above say what to fix. ***
echo *** Tip: the one-window app shows the same steps with buttons: run.bat app ***
echo.
pause
exit /b 1
