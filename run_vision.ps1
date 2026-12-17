[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSCommandPath
Set-Location -LiteralPath $projectRoot

$dataDir = Join-Path $projectRoot "data"
$logDir = Join-Path $dataDir "logs"
New-Item -ItemType Directory -Path $logDir -Force | Out-Null
$launcherLog = Join-Path $logDir "launcher.log"
$stdoutLog = Join-Path $logDir "vision.stdout.log"
$stderrLog = Join-Path $logDir "vision.stderr.log"

function Write-LauncherLog([string]$Message) {
    $line = "{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
    Add-Content -LiteralPath $launcherLog -Value $line -Encoding UTF8
    Write-Host $Message
}

function Stop-WithError([string]$Message) {
    Write-LauncherLog "ERROR: $Message"
    Write-Host "`nVision could not start. See: $launcherLog" -ForegroundColor Red
    try { Read-Host "Press Enter to close" | Out-Null } catch {}
    exit 1
}

try {
    $requirements = Join-Path $projectRoot "requirements-windows.txt"
    $appScript = Join-Path $projectRoot "vision.py"
    if (-not (Test-Path -LiteralPath $requirements -PathType Leaf)) {
        Stop-WithError "requirements-windows.txt is missing from the project folder."
    }
    if (-not (Test-Path -LiteralPath $appScript -PathType Leaf)) {
        Stop-WithError "vision.py is missing from the project folder."
    }

    # Prefer the Windows Python Launcher so a supported Python version can be
    # selected even when another Python version appears first on PATH.
    $basePython = $null
    $basePythonArgs = @()
    $pyLauncher = Get-Command "py.exe" -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        $pyExe = $pyLauncher.Source
        foreach ($version in @("-3.13", "-3.12", "-3.11", "-3.10")) {
            & $pyExe $version -c 'import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] < (3, 14) else 1)' *> $null
            if ($LASTEXITCODE -eq 0) {
                $basePython = $pyExe
                $basePythonArgs = @($version)
                break
            }
        }
    }
    if (-not $basePython) {
        $pythonCommand = Get-Command "python.exe" -ErrorAction SilentlyContinue
        if ($pythonCommand) {
            $pythonExe = $pythonCommand.Source
            & $pythonExe -c 'import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] < (3, 14) else 1)' *> $null
            if ($LASTEXITCODE -eq 0) { $basePython = $pythonExe }
        }
    }
    if (-not $basePython) {
        Stop-WithError "Install Python 3.10 through 3.13 (64-bit recommended), then click the Vision icon again."
    }

    $venvDir = Join-Path $projectRoot ".venv"
    $venvPython = Join-Path $venvDir "Scripts\python.exe"
    if (Test-Path -LiteralPath $venvPython -PathType Leaf) {
        & $venvPython -c 'import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] < (3, 14) else 1)' *> $null
        if ($LASTEXITCODE -ne 0) {
            # Preserve the old environment for recovery instead of deleting it.
            $backupVenv = "$venvDir.incompatible-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
            Move-Item -LiteralPath $venvDir -Destination $backupVenv
            Write-LauncherLog "Moved incompatible virtual environment to $backupVenv"
        }
    }

    if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
        Write-LauncherLog "Creating the project Python environment. The first launch can take several minutes."
        & $basePython @basePythonArgs -m venv $venvDir
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $venvPython)) {
            Stop-WithError "Could not create .venv. Confirm Python is installed and the project folder is writable."
        }
    }

    $requirementsHash = (Get-FileHash -LiteralPath $requirements -Algorithm SHA256).Hash
    $marker = Join-Path $venvDir ".vision-requirements.sha256"
    $installedHash = if (Test-Path -LiteralPath $marker) { (Get-Content -LiteralPath $marker -Raw).Trim() } else { "" }
    if ($installedHash -ne $requirementsHash) {
        Write-LauncherLog "Installing or updating Vision dependencies. Keep this window open until setup finishes."
        & $venvPython -m pip install --disable-pip-version-check -r $requirements
        if ($LASTEXITCODE -ne 0) {
            Stop-WithError "Dependency installation failed. Check your internet connection and the pip output above, then retry."
        }
        & $venvPython -m pip check
        if ($LASTEXITCODE -ne 0) {
            Stop-WithError "Installed packages have dependency conflicts. Review the pip output above."
        }
        Set-Content -LiteralPath $marker -Value $requirementsHash -Encoding ASCII
    }

    foreach ($folder in @("requests", "responses", "screenshots", "photos", "logs")) {
        New-Item -ItemType Directory -Path (Join-Path $dataDir $folder) -Force | Out-Null
    }

    $handModel = Join-Path $projectRoot "hand_landmarker.task"
    if (-not (Test-Path -LiteralPath $handModel -PathType Leaf)) {
        try {
            Write-LauncherLog "Downloading the optional hand-tracking model."
            $tempModel = "$handModel.part"
            Invoke-WebRequest -Uri "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task" -OutFile $tempModel -UseBasicParsing
            Move-Item -LiteralPath $tempModel -Destination $handModel -Force
        } catch {
            Remove-Item -LiteralPath "$handModel.part" -Force -ErrorAction SilentlyContinue
            Write-LauncherLog "NOTICE: Hand-tracking model download failed; other Vision features can still start. $($_.Exception.Message)"
        }
    }

    # Launch without leaving a terminal open; preserve stdout/stderr for support.
    Write-LauncherLog "Starting Vision from $projectRoot"
    $process = Start-Process -FilePath $venvPython `
        -ArgumentList ('"{0}"' -f $appScript) `
        -WorkingDirectory $projectRoot `
        -WindowStyle Hidden `
        -RedirectStandardOutput $stdoutLog `
        -RedirectStandardError $stderrLog `
        -PassThru
    Start-Sleep -Seconds 2
    $process.Refresh()
    if ($process.HasExited -and $process.ExitCode -ne 0) {
        $tail = if (Test-Path -LiteralPath $stderrLog) { (Get-Content -LiteralPath $stderrLog -Tail 20) -join "`n" } else { "" }
        Stop-WithError "Vision exited during startup (code $($process.ExitCode)). $tail"
    }
    Write-LauncherLog "Vision started (PID $($process.Id))."
} catch {
    Stop-WithError $_.Exception.Message
}
