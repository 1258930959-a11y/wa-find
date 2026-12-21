@echo off
chcp 65001 >nul
cd /d %~dp0
title 蛙找 WaFind - 构建 exe

echo ============================================
echo   蛙找 WaFind 一键构建 Windows exe
echo   需要：Python 3.10+（勾选 Add to PATH）
echo ============================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [错误] 没找到 python。请先安装 Python 3.10+，
    echo        安装时勾选 "Add python.exe to PATH"，然后重新双击本脚本。
    pause
    exit /b 1
)

echo [1/3] 安装构建依赖（PySide6-Essentials + PyInstaller）...
python -m pip install --upgrade pip
python -m pip install -r requirements-build.txt
if errorlevel 1 (
    echo [错误] 依赖安装失败，请检查网络后重试。
    pause
    exit /b 1
)

echo.
echo [2/3] 生成头像/图标与演示文件...
python assets\make_assets.py
python make_demo.py
echo.
echo [3/3] 打包单文件 exe（约需 1-3 分钟）...
python -m PyInstaller --noconfirm --clean --onefile --windowed ^
    --name WaFind ^
    --icon assets\wafind.ico ^
    --add-data "assets\frog.png;assets" ^
    --add-data "demo;demo" ^
    wa_find_qt.py
if errorlevel 1 (
    echo [错误] 打包失败，请把上面的报错截图发给 Muse。
    pause
    exit /b 1
)

echo.
echo [完成] 打包成功！
echo   exe 位置：%~dp0dist\WaFind.exe
echo   双击即可运行，不需要装 Python，可直接拷给别人用。
echo.
pause
