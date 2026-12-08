@echo off
rem Open the ForgeForm workspace in its own window.
rem
rem 2026-12-08: double-clicking the launcher no longer auto-opens the workspace
rem (Yu Kai asked for that). Start the service with "start.ps1" / "启动.bat" once,
rem then use THIS file whenever you actually want to open the workspace.
setlocal
set "ROOT=%~dp0"
set "DESKPACK=%ROOT%.desktop-venv\Scripts\pythonw.exe"
set "WINS=%ROOT%tools\desktop_window.py"
set "PORT=7860"

if exist "%DESKPACK%" if exist "%WINS%" (
    start "" "%DESKPACK%" "%WINS%" %PORT%
    exit /b 0
)

rem Fall back to the browser if the desktop runtime is not installed.
start "" "http://127.0.0.1:%PORT%/"
exit /b 0
