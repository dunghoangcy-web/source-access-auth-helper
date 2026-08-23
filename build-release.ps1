param(
    [string]$Python = ".\.venv\Scripts\python.exe",
    [string]$PortalPublic = "..\web-portal\public\downloads"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root
$pythonPath = (Resolve-Path -LiteralPath $Python).Path
$browserPath = Join-Path $root ".build\ms-playwright"
$distPath = Join-Path $root "dist"

& $pythonPath -m pip install -e . pyinstaller
if ($LASTEXITCODE -ne 0) { throw "pip install failed (exit $LASTEXITCODE)" }

$env:PLAYWRIGHT_BROWSERS_PATH = $browserPath
& $pythonPath -m playwright install chromium
# $ErrorActionPreference = "Stop" does NOT catch a non-zero exit code from an
# external process (only PowerShell cmdlet errors/exceptions) - missing this
# check once let the build silently package a release WITHOUT Chromium when the
# download hit a transient network error (DNS), since the script kept going
# straight into packaging as if nothing had happened.
if ($LASTEXITCODE -ne 0) { throw "playwright install chromium failed (exit $LASTEXITCODE) - check network and retry" }

$chromiumDirs = Get-ChildItem -Path $browserPath -Directory -Filter "chromium-*" -ErrorAction SilentlyContinue
if (-not $chromiumDirs) { throw "No chromium-* directory found under $browserPath after install - build would ship without a browser" }

& $pythonPath -m PyInstaller --noconfirm --clean --windowed --onedir `
    --name EBS-Auth-Helper --collect-all playwright `
    "src\ebs_auth_helper\main.py"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed (exit $LASTEXITCODE)" }

Copy-Item -Recurse -Force $browserPath (Join-Path $distPath "EBS-Auth-Helper\ms-playwright")
New-Item -ItemType Directory -Force -Path $PortalPublic | Out-Null
$zip = Join-Path $PortalPublic "EBS-Auth-Helper-windows-x64.zip"
if (Test-Path $zip) { Remove-Item -LiteralPath $zip -Force }
Compress-Archive -Path (Join-Path $distPath "EBS-Auth-Helper\*") -DestinationPath $zip
Write-Host "Release created: $zip"
