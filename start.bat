@echo off
setlocal
title CS2 Clip Organizer

cd /d "%~dp0"

where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python 3.10+ is not installed or not on PATH.
    echo Download Python from https://www.python.org/downloads/ and check "Add Python to PATH".
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating Python virtual environment...
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
)

echo Installing / verifying dependencies...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul 2>&1
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Failed installing dependencies.
    pause
    exit /b 1
)

echo.
echo Starting CS2 Clip Organizer Dashboard...
".venv\Scripts\python.exe" -m cs2_clip_organizer.main
pause
