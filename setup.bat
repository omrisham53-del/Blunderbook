@echo off
cd /d "%~dp0"
where python >nul 2>nul
if %errorlevel%==0 (
    python setup_wizard.py
) else (
    echo Could not find Python on this computer.
    echo Install it first -- see the manual's "Install Python" step -- then run this again.
)
echo.
pause
