# Vedant setup: installs everything, saves your free Gemini key, and runs a self-check.
# Run it from this folder:   powershell -ExecutionPolicy Bypass -File .\setup.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path .venv\Scripts\python.exe)) {
    Write-Host "Creating Python environment..." -ForegroundColor Cyan
    python -m venv .venv
}
Write-Host "Installing packages (first time takes a few minutes)..." -ForegroundColor Cyan
.\.venv\Scripts\python -m pip install --upgrade pip -q
.\.venv\Scripts\pip install -r requirements.txt -q

$envFile = Join-Path $PSScriptRoot ".env"
function Set-EnvKey($name, $value) {
    $lines = if (Test-Path $envFile) { @(Get-Content $envFile) } else { @() }
    $updated = $false
    $out = foreach ($line in $lines) {
        if ($line -match "^\s*$name=") {
            $updated = $true
            "$name=$value"
        } else {
            $line
        }
    }
    if (-not $updated) { $out += "$name=$value" }
    $out | Set-Content -Encoding utf8 $envFile
}

function Prompt-FreeKey($envName, $label, $url, $hint, $optional) {
    $has = (Test-Path $envFile) -and ((Get-Content $envFile -Raw) -match "(?m)^\s*$envName=\S+")
    if ($has) {
        if ((Read-Host "$label key is already saved. Replace it? (y/N)") -ne "y") { return }
    } elseif ($optional) {
        Write-Host ""
        if ((Read-Host "Add a FREE $label key ($hint)? (y/N)") -ne "y") { return }
    }
    Write-Host ""
    Write-Host "Get a FREE $label key (no credit card): $url" -ForegroundColor Yellow
    Start-Process $url
    $key = Read-Host "Paste your $label key here (Enter to skip)"
    if ($key.Trim()) {
        Set-EnvKey $envName $key.Trim()
        Write-Host "Saved $envName to .env (stays on your laptop, never committed)." -ForegroundColor Green
    }
}

Prompt-FreeKey "GEMINI_API_KEY" "Gemini" "https://aistudio.google.com/apikey" "vision, browser & search" $false
Prompt-FreeKey "GROQ_API_KEY" "Groq" "https://console.groq.com/keys" "ultra-fast free chat/tools + huge daily quota" $true
Prompt-FreeKey "OPENROUTER_API_KEY" "OpenRouter" "https://openrouter.ai/keys" "free auto-router backup (openrouter/free)" $true

if ((Read-Host "Start Vedant automatically when Windows starts? (y/N)") -eq "y") {
    $startup = [Environment]::GetFolderPath("Startup")
    $ws = New-Object -ComObject WScript.Shell
    $lnk = $ws.CreateShortcut((Join-Path $startup "Vedant.lnk"))
    $lnk.TargetPath = (Join-Path $PSScriptRoot ".venv\Scripts\pythonw.exe")
    $lnk.Arguments = "-m vedant"
    $lnk.WorkingDirectory = $PSScriptRoot
    $lnk.Description = "Vedant voice assistant"
    $lnk.Save()
    Write-Host "Added to Startup. Remove it any time from: $startup" -ForegroundColor Green
}

Write-Host "`nRunning the self-check..." -ForegroundColor Cyan
.\.venv\Scripts\python -m vedant --check
Write-Host "`nStart Vedant by double-clicking Start-Vedant.bat" -ForegroundColor Green
