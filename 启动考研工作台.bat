@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 2027 考研工作台

python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/bootstrap', timeout=1)" >nul 2>&1
if %errorlevel%==0 (
    start "" "http://127.0.0.1:8765/"
    exit /b 0
)

echo 正在启动 2027 考研工作台...
start "" cmd /c "timeout /t 2 >nul & start http://127.0.0.1:8765/"
python server.py
pause
