@echo off
setlocal
title CS2 Clip Organizer (System Tray)

cd /d "%~dp0"

if not exist ".venv\Scripts\pythonw.exe" (
    echo Setting up virtual environment and dependencies first...
    python -m venv .venv
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
)

start "" ".venv\Scripts\pythonw.exe" -m cs2_clip_organizer.main --tray
exit /b 0
