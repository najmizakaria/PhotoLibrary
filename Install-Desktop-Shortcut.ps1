# Creates clean Desktop and Start Menu shortcuts for PhotoLibrary (silent windowless launcher)
param(
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$SilentLauncher = Join-Path $RootDir "Launch-PhotoLibrary-Silent.vbs"
$DesktopShortcut = Join-Path ([Environment]::GetFolderPath("Desktop")) "PhotoLibrary.lnk"
$StartMenuDir = Join-Path ([Environment]::GetFolderPath("Programs")) "PhotoLibrary"
$StartMenuShortcut = Join-Path $StartMenuDir "PhotoLibrary.lnk"

if ($Uninstall) {
    foreach ($p in @($DesktopShortcut, $StartMenuShortcut)) {
        if (Test-Path $p) {
            Remove-Item -Force $p
            Write-Host "Removed shortcut: $p" -ForegroundColor Yellow
        }
    }
    if (Test-Path $StartMenuDir) {
        Remove-Item -Force -Recurse $StartMenuDir
    }
    Write-Host "PhotoLibrary shortcuts removed cleanly." -ForegroundColor Green
    exit 0
}

if (-not (Test-Path $SilentLauncher)) {
    Write-Error "Silent launcher not found at $SilentLauncher"
    exit 1
}

$WshShell = New-Object -ComObject WScript.Shell

function New-PhotoLibraryShortcut {
    param([string]$ShortcutPath)
    $parent = Split-Path -Parent $ShortcutPath
    if (-not (Test-Path $parent)) {
        New-Item -ItemType Directory -Force -Path $parent | Out-Null
    }
    $Shortcut = $WshShell.CreateShortcut($ShortcutPath)
    $Shortcut.TargetPath = "$env:SystemRoot\System32\wscript.exe"
    $Shortcut.Arguments = "`"$SilentLauncher`""
    $Shortcut.WorkingDirectory = $RootDir
    $Shortcut.Description = "PhotoLibrary — Local-First Privacy-Respecting Media Manager"
    $CustomIcon = Join-Path $RootDir "assets\photolibrary.ico"
    if (Test-Path $CustomIcon) {
        $Shortcut.IconLocation = "$CustomIcon,0"
    } else {
        $Shortcut.IconLocation = "$env:SystemRoot\System32\imageres.dll,67"
    }
    $Shortcut.Save()
    Write-Host "Created shortcut: $ShortcutPath" -ForegroundColor Green
}

New-PhotoLibraryShortcut -ShortcutPath $DesktopShortcut
New-PhotoLibraryShortcut -ShortcutPath $StartMenuShortcut
Write-Host "Done! You can now launch PhotoLibrary from your Desktop or Start Menu with zero console popup." -ForegroundColor Cyan
