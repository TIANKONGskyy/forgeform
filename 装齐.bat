@echo off
rem One-click "install everything": Python deps, Ollama runtime + chat model,
rem image model, 3D weights, and config.json. Auto-picks the plan that fits
rem this machine (a 6 GB laptop gets the direct SD1.5 + 2mini stack, no ComfyUI).
rem Safe to run again after Ctrl+C: downloads resume.
rem ASCII only: cmd reads this file as GBK, Chinese text would be garbled.
rem Python prints Chinese; switch the console to UTF-8 so it is not mojibake.
setlocal
chcp 65001 >nul
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PYTHONPATH="
cd /d "%~dp0"

set "PY="
if exist "%~dp0.venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"
if not defined PY (
    where python >nul 2>nul
    if not errorlevel 1 set "PY=python"
)
if not defined PY (
    echo Python 3.10+ not found.
    echo   Install it first: https://www.python.org/downloads/
    echo   Check "Add python.exe to PATH" during setup.
    pause
    exit /b 1
)

echo ==============================================
echo  ForgeForm - install everything
echo ==============================================
echo  Plan is picked automatically from this PC's GPU / RAM / disk.
echo  Expect 10-30 GB of downloads. Ctrl+C is safe; rerun to resume.
echo.
"%PY%" -u "tools\auto_setup.py" %*
set "CODE=%ERRORLEVEL%"
echo.
if "%CODE%"=="0" (
    echo Done. Double click the launcher to start.
) else (
    echo Exit code %CODE% - not finished. Run this file again to resume.
)
pause
exit /b %CODE%
