# Builds a clean, verified portable release ZIP of PhotoLibrary in dist-release/
param(
    [string]$Version = "1.0.0",
    [switch]$SkipTests
)

$ErrorActionPreference = "Stop"

$PackagingDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RootDir = Split-Path -Parent $PackagingDir
$PythonExe = Join-Path $RootDir "engine\.venv\Scripts\python.exe"
$PytestExe = Join-Path $RootDir "engine\.venv\Scripts\pytest.exe"
$WebDir = Join-Path $RootDir "web"
$ReleaseDir = Join-Path $RootDir "dist-release"
$StageDir = Join-Path $ReleaseDir "PhotoLibrary-$Version"
$ZipPath = Join-Path $ReleaseDir "PhotoLibrary-$Version-portable.zip"

if (-not $SkipTests) {
    Write-Host "[1/4] Running full test suite..." -ForegroundColor Cyan
    & $PytestExe (Join-Path $RootDir "engine\tests")
    if ($LASTEXITCODE -ne 0) { throw "Pytest failed; aborting release build." }
}

Write-Host "[2/4] Building React production UI bundle..." -ForegroundColor Cyan
$NpmCmd = "C:\Program Files\nodejs\npm.cmd"
if (Test-Path $NpmCmd) {
    $env:PATH = "C:\Program Files\nodejs;" + $env:PATH
} else {
    $NpmCmd = "npm.cmd"
}
Push-Location $WebDir
try {
    & $NpmCmd run build
    if ($LASTEXITCODE -ne 0) { throw "Web build failed." }
} finally {
    Pop-Location
}

Write-Host "[3/4] Staging portable files..." -ForegroundColor Cyan
if (Test-Path $StageDir) { Remove-Item -Recurse -Force $StageDir }
New-Item -ItemType Directory -Force -Path $StageDir | Out-Null

foreach ($f in @(
    "Launch-PhotoLibrary.bat",
    "Launch-PhotoLibrary.ps1",
    "Launch-PhotoLibrary-Silent.vbs",
    "Install-Desktop-Shortcut.ps1",
    "README.md"
)) {
    Copy-Item (Join-Path $RootDir $f) -Destination $StageDir
}

$StageAssets = Join-Path $StageDir "assets"
New-Item -ItemType Directory -Force -Path $StageAssets | Out-Null
Copy-Item (Join-Path $RootDir "assets\*") -Destination $StageAssets -Recurse

$StageWebDist = Join-Path $StageDir "web\dist"
New-Item -ItemType Directory -Force -Path $StageWebDist | Out-Null
Copy-Item (Join-Path $WebDir "dist\*") -Destination $StageWebDist -Recurse

$StageEngine = Join-Path $StageDir "engine"
New-Item -ItemType Directory -Force -Path $StageEngine | Out-Null
Copy-Item (Join-Path $RootDir "engine\pyproject.toml") -Destination $StageEngine
Copy-Item (Join-Path $RootDir "engine\photolibrary_engine") -Destination $StageEngine -Recurse
Get-ChildItem -Path $StageEngine -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force

Write-Host "[4/4] Creating portable ZIP archive..." -ForegroundColor Cyan
if (Test-Path $ZipPath) { Remove-Item -Force $ZipPath }
Compress-Archive -Path $StageDir -DestinationPath $ZipPath -CompressionLevel Optimal
$Hash = (Get-FileHash -Path $ZipPath -Algorithm SHA256).Hash
Write-Host "Portable bundle ready: $ZipPath" -ForegroundColor Green
Write-Host "SHA-256: $Hash" -ForegroundColor Gray
