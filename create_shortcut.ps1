# ==============================================================================
# VISION 1.2 - Desktop Shortcut Generator
# Creates a desktop shortcut pointing to the self-bootstrapping PowerShell launcher.
# The shortcut resolves the project folder dynamically and does not require a batch launcher.
# ==============================================================================

[CmdletBinding()]
param(
    [string]$DestinationDir = ""
)

$ErrorActionPreference = "Stop"

Write-Host "===================================================" -ForegroundColor Cyan
Write-Host "     VISION 1.2 - Desktop Shortcut Generator       " -ForegroundColor Cyan
Write-Host "===================================================" -ForegroundColor Cyan
Write-Host ""

try {
    # 1. Determine script directory (project root on USB drive)
    $scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Definition
    if (-not $scriptDir) {
        $scriptDir = (Get-Item -Path ".").FullName
    }

    $launcher = Join-Path $scriptDir "run_vision.ps1"
    if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) {
        throw "run_vision.ps1 is missing from $scriptDir"
    }

    $customIcon = Join-Path $scriptDir "assets\vision.ico"
    $powershellExe = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
    if (-not (Test-Path -LiteralPath $powershellExe -PathType Leaf)) {
        throw "Windows PowerShell was not found at $powershellExe"
    }

    # 2. Resolve the actual Windows Shell Desktop first (OneDrive may redirect it).
    $wshShell = New-Object -ComObject WScript.Shell
    $desktopDir = $DestinationDir
    if (-not $desktopDir) {
        try {
            $desktopDir = $wshShell.SpecialFolders("Desktop")
        } catch {}

        # Try Registry User Shell Folders first (handles OneDrive desktop redirection accurately)
        if (-not $desktopDir) { try {
            $regPath = Get-ItemPropertyValue -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders" -Name "Desktop" -ErrorAction SilentlyContinue
            if ($regPath) {
                $desktopDir = [System.Environment]::ExpandEnvironmentVariables($regPath)
            }
        } catch {} }

        # Fallback to .NET SpecialFolder
        if (-not $desktopDir) {
            try {
                $special = [Environment]::GetFolderPath([Environment+SpecialFolder]::DesktopDirectory)
                if ($special) { $desktopDir = $special }
            } catch {}
        }

        # Fallback to standard USERPROFILE\Desktop
        if (-not $desktopDir -and $env:USERPROFILE) {
            $candidate = Join-Path $env:USERPROFILE "Desktop"
            $desktopDir = $candidate
        }
    }

    if (-not $desktopDir) {
        Write-Host "[ERROR] Could not resolve the Desktop directory path." -ForegroundColor Red
        exit 1
    }

    $shortcutPath = Join-Path $desktopDir "VISION AI.lnk"

    # 3. Create the shortcut in the resolved Desktop directory.
    $shortcut = $wshShell.CreateShortcut($shortcutPath)

    # 4. The PS launcher creates/repairs .venv before starting the app.
    $shortcut.TargetPath = $powershellExe
    $shortcut.Arguments = "-NoLogo -NoProfile -ExecutionPolicy Bypass -File `"$launcher`""
    $shortcut.WorkingDirectory = $scriptDir
    $shortcut.Description = "VISION AI - Advanced Desktop Voice Assistant"

    # Icon configuration: Use custom icon if present, otherwise shell32.dll holographic/display icon
    if (Test-Path $customIcon) {
        $shortcut.IconLocation = "$customIcon,0"
    } else {
        $shortcut.IconLocation = "$env:SystemRoot\System32\shell32.dll,13"
    }

    $shortcut.Save()

    # Also save a copy inside the project folder for immediate local launch convenience
    $localShortcutPath = Join-Path $scriptDir "VISION AI.lnk"
    try {
        $localShortcut = $wshShell.CreateShortcut($localShortcutPath)
        $localShortcut.TargetPath = $powershellExe
        $localShortcut.Arguments = "-NoLogo -NoProfile -ExecutionPolicy Bypass -File `"$launcher`""
        $localShortcut.WorkingDirectory = $scriptDir
        $localShortcut.Description = "VISION AI - Advanced Desktop Voice Assistant"
        if (Test-Path $customIcon) {
            $localShortcut.IconLocation = "$customIcon,0"
        } else {
            $localShortcut.IconLocation = "$env:SystemRoot\System32\shell32.dll,13"
        }
        $localShortcut.Save()
    } catch {}

    # 5. Clean up COM object
    [System.Runtime.Interopservices.Marshal]::ReleaseComObject($wshShell) | Out-Null

    Write-Host "[OK] Desktop shortcut created successfully!" -ForegroundColor Green
    Write-Host "     Name:     VISION AI.lnk" -ForegroundColor White
    Write-Host "     Location: $shortcutPath" -ForegroundColor White
    Write-Host "     Target:   $($shortcut.TargetPath) $($shortcut.Arguments)" -ForegroundColor White
    Write-Host "     WorkDir:  $scriptDir" -ForegroundColor White
    Write-Host ""
    Write-Host "You can now double-click 'VISION AI' on your Desktop to start VISION!" -ForegroundColor Cyan
    Write-Host ""
    exit 0
}
catch {
    Write-Host "[ERROR] Failed to create desktop shortcut: $_" -ForegroundColor Red
    exit 1
}
