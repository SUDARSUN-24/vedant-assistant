# Builds dist\Vedant.exe with PyInstaller. Run from the project folder:
#   .\build.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$python = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $python)) { throw "Create the virtual environment first (see README, Setup)." }

& $python -m pip install --quiet "pyinstaller>=6.0"
if ($LASTEXITCODE -ne 0) { throw "Could not install PyInstaller." }

# The icon is drawn in code (ui/theme.py); render it to an .ico for the executable.
New-Item -ItemType Directory -Force build | Out-Null
& $python -c "from PySide6.QtWidgets import QApplication; app = QApplication([]); from ui.theme import app_icon; import sys; sys.exit(0 if app_icon().pixmap(256, 256).save('build/vedant.ico') else 1)"
$icon = if ($LASTEXITCODE -eq 0) { @("--icon", (Resolve-Path "build\vedant.ico").Path) } else { Write-Warning "Icon could not be rendered; building without one."; @() }

# --collect-data speech_recognition : bundles flac-win32.exe, which the Google recognizer needs
# --hidden-import pyttsx3.drivers.* : pyttsx3 loads its SAPI5 driver by name at run time
& $python -m PyInstaller --noconfirm --clean --onefile --windowed --name Vedant @icon `
    --collect-data speech_recognition `
    --hidden-import pyttsx3.drivers `
    --hidden-import pyttsx3.drivers.sapi5 `
    --specpath build `
    main.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed (exit code $LASTEXITCODE)." }

Write-Host ""
Write-Host "Built dist\Vedant.exe. Check it with:  .\dist\Vedant.exe --selftest ; Get-Content .\dist\selftest.txt"
