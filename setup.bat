@echo off
cd /d "%~dp0"
where python >nul 2>nul
if not %errorlevel%==0 (
    echo Could not find Python on this computer.
    echo Install it first -- see the manual's "Install Python" step -- then run this again.
    echo.
    pause
    exit /b
)
if not exist ".venv\Scripts\python.exe" (
    echo Setting up a private Python environment for this project (one-time, a few seconds^)...
    python -m venv .venv
)
".venv\Scripts\python.exe" setup_wizard.py
echo.
pause
