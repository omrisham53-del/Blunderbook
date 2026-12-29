@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    set "PYEXE=.venv\Scripts\python.exe"
) else (
    where python >nul 2>nul
    if %errorlevel%==0 (
        set "PYEXE=python"
    ) else (
        echo Could not find Python on this computer.
        echo Install it first -- see the manual's "Install Python" step -- then run this again.
        echo.
        pause
        exit /b
    )
)
"%PYEXE%" run_session.py
echo.
pause
