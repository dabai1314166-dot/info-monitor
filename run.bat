@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    py -3 -m venv .venv || goto failed
)
.venv\Scripts\python.exe -c "import streamlink, requests, yaml, playwright.sync_api" 2>nul
if errorlevel 1 (
    .venv\Scripts\python.exe -m pip install -r requirements.txt || goto failed
)
.venv\Scripts\python.exe main.py || goto failed
exit /b 0
:failed
echo Setup or startup failed. Check Python 3.11-3.13 and the messages above.
pause
exit /b 1
