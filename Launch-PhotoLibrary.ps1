# Launch PhotoLibrary as a local Windows desktop window (Edge/Chrome --app mode)
param(
    [switch]$SmokeTest
)

$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonExe = Join-Path $RootDir "engine\.venv\Scripts\python.exe"
$WebDir = Join-Path $RootDir "web"
$WebDistDir = Join-Path $WebDir "dist"

if (-not (Test-Path $PythonExe)) {
    Write-Error "Python engine environment not found at $PythonExe. Run setup in engine/ first."
    exit 1
}

if (-not (Test-Path (Join-Path $WebDistDir "index.html"))) {
    Write-Host "Building PhotoLibrary desktop UI..." -ForegroundColor Cyan
    $NpmCmd = "C:\Program Files\nodejs\npm.cmd"
    if (-not (Test-Path $NpmCmd)) { $NpmCmd = "npm.cmd" }
    Push-Location $WebDir
    try {
        if (-not (Test-Path (Join-Path $WebDir "node_modules"))) {
            & $NpmCmd install
        }
        & $NpmCmd run build
    } finally {
        Pop-Location
    }
}

# Generate a random 256-bit per-session bearer token (kept only in memory/env)
$TokenBytes = New-Object byte[] 32
[System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($TokenBytes)
$SessionToken = [Convert]::ToBase64String($TokenBytes).Replace('+', '-').Replace('/', '_').TrimEnd('=')

$Psi = New-Object System.Diagnostics.ProcessStartInfo
$Psi.FileName = $PythonExe
$Psi.Arguments = "-m photolibrary_engine --host 127.0.0.1 --port 0 --web-dist-dir `"$WebDistDir`""
$Psi.WorkingDirectory = $RootDir
$Psi.UseShellExecute = $false
$Psi.RedirectStandardOutput = $true
$Psi.RedirectStandardError = $true
$Psi.CreateNoWindow = $true
$Psi.EnvironmentVariables["PHOTOLIBRARY_SESSION_TOKEN"] = $SessionToken
$Psi.EnvironmentVariables["PYTHONUNBUFFERED"] = "1"

Write-Host "Starting local PhotoLibrary engine..." -ForegroundColor Cyan
$EngineProc = New-Object System.Diagnostics.Process
$EngineProc.StartInfo = $Psi
$StderrLines = New-Object System.Collections.Generic.List[string]
$ErrEvent = Register-ObjectEvent -InputObject $EngineProc -EventName ErrorDataReceived -Action {
    if ($null -ne $EventArgs.Data) {
        $Event.MessageData.Add($EventArgs.Data)
    }
} -MessageData $StderrLines
[void]$EngineProc.Start()
$EngineProc.BeginErrorReadLine()

$ReadyPrefix = "PHOTOLIBRARY_READY "
$Handshake = $null

try {
    $Deadline = (Get-Date).AddSeconds(15)
    $LineTask = $EngineProc.StandardOutput.ReadLineAsync()
    while ((Get-Date) -lt $Deadline) {
        if ($LineTask.Wait(250)) {
            $Line = $LineTask.Result
            if ($null -eq $Line) {
                $ErrOut = ($StderrLines -join "`n")
                throw "PhotoLibrary engine closed stdout before ready (code $($EngineProc.ExitCode)):`n$ErrOut"
            }
            if ($Line.StartsWith($ReadyPrefix)) {
                $Handshake = $Line.Substring($ReadyPrefix.Length) | ConvertFrom-Json
                break
            }
            $LineTask = $EngineProc.StandardOutput.ReadLineAsync()
        } elseif ($EngineProc.HasExited) {
            $ErrOut = ($StderrLines -join "`n")
            throw "PhotoLibrary engine exited prematurely (code $($EngineProc.ExitCode)):`n$ErrOut"
        }
    }

    if ($null -eq $Handshake) {
        throw "Timed out waiting for local PhotoLibrary engine handshake."
    }

    $BootstrapUrl = $Handshake.bootstrap_url
    $BaseUrl = "http://$($Handshake.host):$($Handshake.port)"
    Write-Host "PhotoLibrary ready at $BaseUrl (PID $($Handshake.pid))" -ForegroundColor Green

    if ($SmokeTest) {
        $Health = Invoke-RestMethod `
            -Method Get `
            -Uri "$BaseUrl/api/v1/health" `
            -Headers @{ Authorization = "Bearer $SessionToken" } `
            -TimeoutSec 5
        Write-Host "Smoke test OK: status=$($Health.status), schema=v$($Health.schema_version), wal=$($Health.journal_mode)" -ForegroundColor Green
        return
    }

    # Prefer Google Chrome (with Edge fallback) in dedicated frameless --app desktop window mode
    $BrowserCandidates = @(
        "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
        "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
        "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe",
        "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
        "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe"
    )
    $BrowserExe = $BrowserCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1

    if ($null -ne $BrowserExe) {
        $ProfileDir = Join-Path $env:LOCALAPPDATA "PhotoLibrary\DesktopWindowProfile"
        New-Item -ItemType Directory -Force -Path $ProfileDir | Out-Null

        $BrowserArgs = @(
            "--app=$BootstrapUrl",
            "--user-data-dir=`"$ProfileDir`"",
            "--window-size=1280,820",
            "--no-first-run",
            "--no-default-browser-check"
        )
        $BrowserProc = Start-Process -FilePath $BrowserExe -ArgumentList $BrowserArgs -PassThru
        Write-Host "Opened PhotoLibrary desktop window. Close the window to shut down the engine cleanly." -ForegroundColor Gray
        Wait-Process -Id $BrowserProc.Id -ErrorAction SilentlyContinue
    } else {
        Write-Host "No Edge/Chrome found; opening default browser..." -ForegroundColor Yellow
        Start-Process $BootstrapUrl
        Read-Host "Press Enter here when you are ready to stop the local engine"
    }
} finally {
    if ($null -ne $ErrEvent) {
        Unregister-Event -SubscriptionId $ErrEvent.Id -ErrorAction SilentlyContinue
    }
    if ($null -ne $EngineProc -and -not $EngineProc.HasExited) {
        if ($null -ne $Handshake) {
            try {
                Invoke-RestMethod `
                    -Method Post `
                    -Uri "http://$($Handshake.host):$($Handshake.port)/api/v1/system/shutdown" `
                    -Headers @{ Authorization = "Bearer $SessionToken" } `
                    -TimeoutSec 3 | Out-Null
            } catch {
                # Fall through to wait/kill
            }
        }
        if (-not $EngineProc.WaitForExit(5000)) {
            $EngineProc.Kill()
        }
        Write-Host "Local PhotoLibrary engine stopped cleanly." -ForegroundColor Gray
    }
}
