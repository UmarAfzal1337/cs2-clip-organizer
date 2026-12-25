@echo off
setlocal
title Build CS2 Clip Organizer EXE

cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment...
    python -m venv .venv
)

".venv\Scripts\python.exe" -m pip install -r requirements.txt pyinstaller
if errorlevel 1 (
    echo [ERROR] Dependency installation failed.
    pause
    exit /b 1
)

echo Building standalone CS2ClipOrganizer.exe...
".venv\Scripts\pyinstaller.exe" ^
    --noconfirm ^
    --onefile ^
    --name "CS2ClipOrganizer" ^
    --add-data "cs2_clip_organizer/static;cs2_clip_organizer/static" ^
    --hidden-import "uvicorn.logging" ^
    --hidden-import "uvicorn.loops.auto" ^
    --hidden-import "uvicorn.protocols.http.auto" ^
    --hidden-import "uvicorn.lifespan.on" ^
    cs2_clip_organizer/main.py

if errorlevel 1 (
    echo [ERROR] PyInstaller build failed.
    pause
    exit /b 1
)

echo.
echo [SUCCESS] Built dist\CS2ClipOrganizer.exe
pause
