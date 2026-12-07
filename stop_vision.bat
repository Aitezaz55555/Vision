@echo off
setlocal
set "PROJECT_DIR=%~dp0"
if "%PROJECT_DIR:~-1%"=="\" set "PROJECT_DIR=%PROJECT_DIR:~0,-1%"
cd /d "%PROJECT_DIR%"
title VISION AI - Stop Assistant

echo ===================================================
echo             STOPPING VISION AI
echo ===================================================
echo Project Scope: %PROJECT_DIR%
echo.

set "PY_CMD="
if exist ".venv\Scripts\python.exe" (
    set "PY_CMD=.venv\Scripts\python.exe"
) else (
    where python >nul 2>nul
    if %errorlevel% equ 0 set "PY_CMD=python"
)

if defined PY_CMD (
    "%PY_CMD%" -c "import os, psutil; root = os.path.normcase(os.path.abspath('.')); targets = [p for p in psutil.process_iter(['pid', 'name', 'cmdline']) if (p.info.get('name') or '').lower().startswith(('python', 'pythonw')) and p.pid != os.getpid() and (lambda cmd: root in os.path.normcase(cmd) and any(os.path.normcase(os.path.join(root, s)) in os.path.normcase(cmd) for s in ('vision.py', 'interface.py')))(' '.join(p.info.get('cmdline') or []))]; [p.terminate() for p in targets]; _, alive = psutil.wait_procs(targets, timeout=2.5); [p.kill() for p in alive]; print(f'[OK] Stopped {len(targets)} VISION process(es) scoped to {root}.')"
) else (
    echo [WARNING] Python not found; cannot inspect VISION process command lines safely.
)

:: Clear speaking flag if left over
if exist "data\speaking.flag" del /f /q "data\speaking.flag" >nul 2>&1
if exist "speaking.flag" del /f /q "speaking.flag" >nul 2>&1

echo.
echo ===================================================
echo [SUCCESS] VISION AI stop sequence complete.
echo ===================================================
echo.
if not "%~1"=="--nopause" pause
