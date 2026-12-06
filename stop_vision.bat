@echo off
setlocal
cd /d "%~dp0"
title VISION AI - Stop Assistant

echo ===================================================
echo             STOPPING VISION AI
echo ===================================================
echo.

set "PY_CMD="
if exist ".venv\Scripts\python.exe" (
    set "PY_CMD=.venv\Scripts\python.exe"
) else (
    where python >nul 2>nul
    if %errorlevel% equ 0 set "PY_CMD=python"
)

if defined PY_CMD (
    "%PY_CMD%" -c "import os, psutil; targets = [p for p in psutil.process_iter(['pid', 'name', 'cmdline']) if (p.info.get('name') or '').lower().startswith(('python', 'pythonw')) and p.pid != os.getpid() and any(k in ' '.join(p.info.get('cmdline') or []) for k in ('vision.py', 'interface.py'))]; [p.terminate() for p in targets]; _, alive = psutil.wait_procs(targets, timeout=2.5); [p.kill() for p in alive]; print(f'[OK] Stopped {len(targets)} VISION process(es).')"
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
pause
