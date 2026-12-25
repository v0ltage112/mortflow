@echo off
setlocal
REM mortflow launcher: a small menu so no commands need typing.
cd /d "%~dp0"

call "%~dp0bootstrap.bat" || goto :err

REM Clear stale environment overrides so Explorer-launched runs use the
REM machine-local paths.yaml config rather than an old OneDrive path.
set "MORTGAGE_DATA_DIR="
set "MORTGAGE_OUT_DIR="

for /f "delims=" %%i in ('python tools\_resolve.py data') do set "DATA_DIR=%%i"
for /f "delims=" %%i in ('python tools\_resolve.py out') do set "OUT_DIR=%%i"
REM Deleting the output folder is fine: recreate it at the configured path.
if not exist "%OUT_DIR%" mkdir "%OUT_DIR%" >nul 2>&1

:menu
echo.
echo ==================================================
echo   mortflow
echo ==================================================
echo   Data folder: %DATA_DIR%
echo   Out folder:  %OUT_DIR%
echo.
echo   1. Check my files        (lists anything missing or wrong)
echo   2. Run mortflow          (updates all properties)
echo   3. Open the last summary
echo   4. Set up my data folder
echo   5. Open the one-window app (folders, workbook, check, run, results)
echo   6. Exit
echo.
set "choice="
set /p "choice=Type a number and press Enter: "
if not defined choice (
  echo Please type a number from 1 to 6, then press Enter.
  goto menu
)
if "%choice%"=="1" goto check
if "%choice%"=="2" goto run
if "%choice%"=="3" goto open
if "%choice%"=="4" goto setup
if "%choice%"=="5" goto app
if "%choice%"=="6" goto end
echo Please type a number from 1 to 6.
goto menu

:check
python -m mortflow check
goto menu

:run
if /i "%DATA_DIR%"=="%~dp0data_sample" (
  echo.
  echo No local data configured - mortflow would use the bundled sample data.
  echo Point it at your own data first (option 4), or run run_sample.bat for the sample.
  echo.
  goto menu
)
if not exist "%DATA_DIR%\portfolio.yaml" (
  echo.
  echo portfolio.yaml not found in "%DATA_DIR%".
  echo Use option 4 to set up your data folder.
  goto menu
)
echo.
echo Running mortflow for: %DATA_DIR%
echo Writing results to:   %OUT_DIR%
echo This can take a minute on a full portfolio. Leave this window open...
echo.
python -m mortflow run --portfolio "%DATA_DIR%\portfolio.yaml" --out "%OUT_DIR%" || goto :err
echo.
echo Done. Results are in: %OUT_DIR%
if exist "%OUT_DIR%\start_here.html" start "" "%OUT_DIR%\start_here.html"
goto menu

:open
if exist "%OUT_DIR%\start_here.html" (
  start "" "%OUT_DIR%\start_here.html"
) else if exist "%OUT_DIR%" (
  start "" "%OUT_DIR%"
) else (
  echo Nothing to open yet. Run mortflow first.
)
goto menu

:setup
python -m mortflow setup
goto menu

:app
python -m mortflow app
goto menu

:end
exit /b 0

:err
echo.
echo *** ERROR: Run failed. See messages above. ***
echo.
pause
goto menu
