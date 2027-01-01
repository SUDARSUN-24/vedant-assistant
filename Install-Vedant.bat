@echo off
rem Double-click this to install Vedant (or to change your keys later).
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File ".\setup.ps1"
echo.
pause
