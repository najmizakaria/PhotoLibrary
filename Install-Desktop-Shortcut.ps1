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

# Copy custom .ico to a content-hashed path in LocalAppData so Windows 11 Explorer
# immediately renders updated icons instead of clinging to its stale path-keyed cache.
$ResolvedIconLocation = "$env:SystemRoot\System32\imageres.dll,67"
$CustomIcon = Join-Path $RootDir "assets\photolibrary.ico"
if (Test-Path $CustomIcon) {
    try {
        $IconHash = (Get-FileHash -Path $CustomIcon -Algorithm SHA256).Hash.Substring(0, 8).ToLowerInvariant()
        $IconCacheDir = Join-Path $env:LOCALAPPDATA "PhotoLibrary\Icons"
        if (-not (Test-Path $IconCacheDir)) {
            New-Item -ItemType Directory -Force -Path $IconCacheDir | Out-Null
        }
        $HashedIcon = Join-Path $IconCacheDir "photolibrary-$IconHash.ico"
        Copy-Item -Force $CustomIcon $HashedIcon
        Get-ChildItem -Path $IconCacheDir -Filter "photolibrary-*.ico" -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -ne $HashedIcon } |
            Remove-Item -Force -ErrorAction SilentlyContinue
        $ResolvedIconLocation = "$HashedIcon,0"
    } catch {
        $ResolvedIconLocation = "$CustomIcon,0"
    }
}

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
    $Shortcut.IconLocation = $ResolvedIconLocation
    $Shortcut.Save()
    Write-Host "Created shortcut: $ShortcutPath" -ForegroundColor Green
}

New-PhotoLibraryShortcut -ShortcutPath $DesktopShortcut
New-PhotoLibraryShortcut -ShortcutPath $StartMenuShortcut

# Notify Windows Shell to refresh Desktop/Start Menu shortcut icons immediately
try {
    Add-Type -Namespace Win32 -Name ShellNotify -MemberDefinition @"
[System.Runtime.InteropServices.DllImport("shell32.dll")]
public static extern void SHChangeNotify(int wEventId, int uFlags, System.IntPtr dwItem1, System.IntPtr dwItem2);
"@ -ErrorAction SilentlyContinue
    [Win32.ShellNotify]::SHChangeNotify(0x08000000, 0x0000, [System.IntPtr]::Zero, [System.IntPtr]::Zero)
} catch {}

Write-Host "Done! You can now launch PhotoLibrary from your Desktop or Start Menu with zero console popup." -ForegroundColor Cyan
