@echo off
chcp 65001 >nul
cd /d %~dp0
if exist dist\WaFind.exe (
    start "" dist\WaFind.exe
    exit
)
where pythonw >nul 2>nul && start "" pythonw wa_find.py && exit
python wa_find.py
pause
