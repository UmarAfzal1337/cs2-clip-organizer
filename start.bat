@echo off
setlocal
title CS2 Clips Organizer 1.1 Setup

cd /d "%~dp0"

where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python 3.10+ is not installed or not on PATH.
    echo Download Python from https://www.python.org/downloads/ and check "Add Python to PATH".
    pause
    exit /b 1
)

if not exist ".venv\Scripts\pythonw.exe" (
    echo Creating Python virtual environment...
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
)

echo Checking / installing dependencies...
".venv\Scripts\python.exe" -m pip install -q -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Failed installing dependencies.
    pause
    exit /b 1
)

REM Launch silently in App Window + Windows System Tray and close CMD immediately!
start "" ".venv\Scripts\pythonw.exe" -m cs2_clip_organizer.main --tray
exit /b 0
