@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "defaultAction="
if "%~1"=="" set "defaultAction=studio"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start.ps1" %defaultAction% %*
if errorlevel 1 (
    pause
    exit /b 1
)
