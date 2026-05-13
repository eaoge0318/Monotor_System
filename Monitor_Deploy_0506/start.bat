@echo off
chcp 65001 >nul
title Monitor Server
echo ========================================
echo   Monitor Reports Server
echo ========================================
if exist "%~dp0python\python.exe" (
    set "PYTHON=%~dp0python\python.exe"
    echo [Python] Embedded Python
) else (
    set "PYTHON=python"
    echo [Python] System Python
)
pushd "%~dp0app"
echo [Start] http://localhost:8081
echo ========================================
"%PYTHON%" server.py
echo.
echo Server stopped.
pause
