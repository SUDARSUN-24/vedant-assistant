# Vedant setup: installs everything, saves your free AI key, and runs a self-check.
# Easiest: double-click Install-Vedant.bat. Or run it from this folder:
#   powershell -ExecutionPolicy Bypass -File .\setup.ps1
# Safe to run again: it keeps what's already there.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
$envFile = Join-Path $PSScriptRoot ".env"

function Step($n, $text) { Write-Host "`n[$n of 4] $text" -ForegroundColor Cyan }
function Stop-Setup($text) { Write-Host "`n$text" -ForegroundColor Red; exit 1 }

function Find-Python {
    # 3.10 to 3.13 have ready-made packages for everything Vedant needs. 3.12 is what it's tested on.
    foreach ($v in "3.12", "3.13", "3.11", "3.10") {
        try { $p = & py "-$v" -c "import sys; print(sys.executable)" 2>$null } catch { $p = $null }
        if ($LASTEXITCODE -eq 0 -and $p) { return $p }
    }
    try { $p = & python -c "import sys; print(sys.executable if (3,10) <= sys.version_info[:2] <= (3,13) else '')" 2>$null } catch { $p = $null }
    if ($LASTEXITCODE -eq 0 -and $p) { return $p }
    return $null
}

# ---------------------------------------------------------------- Python and packages
Step 1 "Python"
if (-not (Test-Path $python)) {
    $found = Find-Python
    if (-not $found) {
        Write-Host "Vedant needs Python 3.12 (free, about 100 MB)."
        if ((Get-Command winget -ErrorAction SilentlyContinue) -and ((Read-Host "Install it now? (Y/n)") -ne "n")) {
            winget install --id Python.Python.3.12 -e --scope user --accept-source-agreements --accept-package-agreements
            $try = Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"
            $found = if (Test-Path $try) { $try } else { Find-Python }
        }
        if (-not $found) { Stop-Setup "Install Python 3.12 from https://www.python.org/downloads/ and run this again." }
    }
    Write-Host "Using $found"
    & $found -m venv .venv
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $python)) { Stop-Setup "Couldn't create the Python environment (.venv)." }
}
Write-Host "Ready."

Step 2 "Packages (a few minutes the first time)"
& $python -m pip install --upgrade pip -q --disable-pip-version-check
& $python -m pip install -r requirements.txt -q --disable-pip-version-check
if ($LASTEXITCODE -ne 0) { Stop-Setup "Some packages didn't install. Check your internet connection and run this again." }
Write-Host "Ready."

# ---------------------------------------------------------------- free AI keys
function Set-EnvKey($name, $value) {
    $lines = if (Test-Path $envFile) { @(Get-Content $envFile) } else { @() }
    $updated = $false
    $out = @(foreach ($line in $lines) {
        if ($line -match "^\s*$name=") { $updated = $true; "$name=$value" } else { $line }
    })
    if (-not $updated) { $out += "$name=$value" }
    [IO.File]::WriteAllLines($envFile, [string[]]$out)  # plain UTF-8
}

function Read-FreeKey($envName, $label, $url, $hint, $optional) {
    $has = (Test-Path $envFile) -and ((Get-Content $envFile -Raw) -match "(?m)^\s*$envName=\S+")
    if ($has) {
        if ((Read-Host "$label key is already saved. Replace it? (y/N)") -ne "y") { return }
    } elseif ($optional) {
        if ((Read-Host "Add a free $label key ($hint)? (y/N)") -ne "y") { return }
    }
    Write-Host "Your browser opens $url. Sign in, create a key and copy it (free, no credit card)." -ForegroundColor Yellow
    Start-Process $url
    $key = (Read-Host "Paste your $label key here (Enter to skip)").Trim()
    if ($key) {
        Set-EnvKey $envName $key
        Write-Host "Saved in .env on this laptop only." -ForegroundColor Green
    }
}

Step 3 "Free AI keys"
Read-FreeKey "GEMINI_API_KEY" "Gemini" "https://aistudio.google.com/apikey" "sees the screen, browser tasks, web search" $false
Read-FreeKey "GROQ_API_KEY" "Groq" "https://console.groq.com/keys" "answers in about a second: recommended" $true
Read-FreeKey "OPENROUTER_API_KEY" "OpenRouter" "https://openrouter.ai/keys" "a spare for when the others run out" $true

# Vedant keeps its Startup shortcut in step with this setting, so save the answer there.
$auto = (Read-Host "`nStart Vedant when you sign in to Windows? (Y/n)") -ne "n"
$value = if ($auto) { "True" } else { "False" }
& $python -c "from vedant.settings import load_settings; load_settings().save_user_value('start_with_windows', $value)"
if ($LASTEXITCODE -ne 0) { Stop-Setup "Couldn't save the settings (config.json)." }

# ---------------------------------------------------------------- does it work?
Step 4 "Self-check (downloads the speech models the first time, about 1 GB)"
& $python -m vedant --check
if ($LASTEXITCODE -ne 0) { Write-Host "`nSomething above says FAIL, with the reason next to it. Vedant may still work without that part." -ForegroundColor Yellow }

Write-Host "`nDone. Three things to try:" -ForegroundColor Green
Write-Host '  1. Say "Hey Vedant, open YouTube".'
Write-Host '  2. Say "connect my phone" and scan the code: then you can control this laptop from your phone.'
Write-Host '  3. Say "learn my voice", so it only listens to you.'
if ((Read-Host "`nStart Vedant now? (Y/n)") -ne "n") { Start-Process (Join-Path $PSScriptRoot "Start-Vedant.bat") -WindowStyle Hidden }
