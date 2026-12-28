@echo off
setlocal
title Build CS2 Clips Organizer 1.1 EXE (No Console)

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

echo Generating CS2 app icon...
".venv\Scripts\python.exe" -c "from pathlib import Path; from cs2_clip_organizer.system_utils import generate_cs2_ico; generate_cs2_ico(Path('build/cs2_clip_organizer.ico'))"

set ICON_ARG=
if exist "build\cs2_clip_organizer.ico" set ICON_ARG=--icon "build\cs2_clip_organizer.ico"

echo Building standalone windowless CS2ClipsOrganizer1.1.exe...
".venv\Scripts\pyinstaller.exe" ^
    --noconfirm ^
    --onefile ^
    --noconsole ^
    %ICON_ARG% ^
    --name "CS2ClipsOrganizer1.1" ^
    --add-data "cs2_clip_organizer/static;cs2_clip_organizer/static" ^
    --hidden-import "uvicorn.logging" ^
    --hidden-import "uvicorn.loops.auto" ^
    --hidden-import "uvicorn.protocols.http.auto" ^
    --hidden-import "uvicorn.lifespan.on" ^
    --hidden-import "pystray._win32" ^
    cs2_clip_organizer/main.py

if errorlevel 1 (
    echo [ERROR] PyInstaller build failed.
    pause
    exit /b 1
)

echo.
echo [SUCCESS] Built windowless dist\CS2ClipsOrganizer1.1.exe (zero CMD window!)
pause
