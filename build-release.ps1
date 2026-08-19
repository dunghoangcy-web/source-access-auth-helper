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
$env:PLAYWRIGHT_BROWSERS_PATH = $browserPath
& $pythonPath -m playwright install chromium
& $pythonPath -m PyInstaller --noconfirm --clean --windowed --onedir `
    --name EBS-Auth-Helper --collect-all playwright `
    "src\ebs_auth_helper\main.py"

Copy-Item -Recurse -Force $browserPath (Join-Path $distPath "EBS-Auth-Helper\ms-playwright")
New-Item -ItemType Directory -Force -Path $PortalPublic | Out-Null
$zip = Join-Path $PortalPublic "EBS-Auth-Helper-windows-x64.zip"
if (Test-Path $zip) { Remove-Item -LiteralPath $zip -Force }
Compress-Archive -Path (Join-Path $distPath "EBS-Auth-Helper\*") -DestinationPath $zip
Write-Host "Release created: $zip"
