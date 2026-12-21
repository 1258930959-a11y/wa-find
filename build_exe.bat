@echo off
cd /d %~dp0
title WaFind - Build exe

echo ============================================
echo   WaFind one-click build Windows exe
echo   Requires: Python 3.10+ (Add to PATH)
echo ============================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] python not found. Install Python 3.10+,
    echo         tick "Add python.exe to PATH", then rerun.
    pause
    exit /b 1
)

echo [1/3] Installing build deps (PySide6-Essentials + PyInstaller)...
python -m pip install --upgrade pip
python -m pip install -r requirements-build.txt
if errorlevel 1 (
    echo [ERROR] Dependency install failed. Check network and retry.
    pause
    exit /b 1
)

echo.
echo [2/3] Generating avatar/icon and demo files...
python assets\make_assets.py
python make_demo.py
echo.
echo [3/3] Packaging single-file exe (about 1-3 minutes)...
python -m PyInstaller --noconfirm --clean --onefile --windowed ^
    --name WaFind ^
    --icon assets\wafind.ico ^
    --add-data "assets\frog.png;assets" ^
    --add-data "demo;demo" ^
    wa_find_qt.py
if errorlevel 1 (
    echo [ERROR] Packaging failed. Send the error above to Muse.
    pause
    exit /b 1
)

echo.
echo [DONE] Build succeeded!
echo   exe: %~dp0dist\WaFind.exe
echo   Double-click to run. No Python needed.
echo.
pause
