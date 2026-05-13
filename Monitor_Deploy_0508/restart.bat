@echo off
chcp 65001 >nul
echo Stopping old Python process...
taskkill /f /im python.exe >nul 2>&1
timeout /t 1 /nobreak >nul
echo Starting Monitor Server...
if exist "%~dp0python\python.exe" (
    pushd "%~dp0app"
    "%~dp0python\python.exe" server.py
) else (
    pushd "%~dp0app"
    python server.py
)
pause
