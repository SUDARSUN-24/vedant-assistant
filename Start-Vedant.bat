@echo off
rem Starts Vedant with no console window. Logs go to data\vedant.log
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Vedant isn't installed yet. Run setup.ps1 first.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m vedant
