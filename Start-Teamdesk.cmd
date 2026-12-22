@echo off
setlocal
cd /d "%~dp0"
python -B server.py --open
if errorlevel 1 (
    echo.
    echo Teamdesk could not start. Read the error above or see README.md.
    pause
)

