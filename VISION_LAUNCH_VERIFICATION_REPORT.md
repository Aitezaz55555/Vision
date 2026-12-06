# VISION — LAUNCH VERIFICATION REPORT

**Date:** 2026-12-06  
**Project Root:** `C:\Users\syeda\OneDrive\Documents\Desktop\Vision`

---

## 1. Root Cause of Desktop Shortcut Failure

Querying `WScript.Shell.SpecialFolders('Desktop')` resolved to `C:\Users\syeda\OneDrive\Documents\Desktop\VISION AI.lnk`. Inspection revealed that its `TargetPath`, `Arguments`, and `WorkingDirectory` were all empty (`''`), while `run_vision_silent.vbs` also did not set `VIRTUAL_ENV` or `.venv\Scripts` on `PATH` and `vision.py`/`interface.py` did not guard `sys.stdout`/`sys.stderr` against `None` under `pythonw.exe`.

---

## 2. Launcher Comparison

| Property | `run_vision.bat` | `VISION AI.lnk` -> `run_vision_silent.vbs` |
|---|---|---|
| **Target / Entry** | `cmd.exe` -> `.venv\Scripts\python.exe vision.py` | `wscript.exe` -> `run_vision_silent.vbs` -> `.venv\Scripts\pythonw.exe vision.py` |
| **Working Directory** | `C:\Users\syeda\OneDrive\Documents\Desktop\Vision` | `C:\Users\syeda\OneDrive\Documents\Desktop\Vision` |
| **`VIRTUAL_ENV`** | `.venv` (via `activate.bat`) | `.venv` (set by `run_vision_silent.vbs`) |
| **`PATH` Prefix** | `.venv\Scripts` | `.venv\Scripts` |
| **Console Window** | Visible | Hidden (silent) |
| **`stdout`/`stderr`** | Console attached | Redirected to `os.devnull` if `None`; file logging in `data\logs\vision.log` |
| **Single-Instance Lock** | `VisionAI_Assistant_SingleInstance_Mutex` | `VisionAI_Assistant_SingleInstance_Mutex` |
| **Clean Shutdown** | `Ctrl+C`, voice `"exit"`, `stop_vision.bat` | `stop_vision.bat`, voice `"exit"`, HUD close |

---

## 3. Actual Desktop Shortcut Test Results

- **Shortcut Repaired:** `C:\Users\syeda\OneDrive\Documents\Desktop\VISION AI.lnk`
  - `TargetPath`: `C:\Windows\System32\wscript.exe`
  - `Arguments`: `"C:\Users\syeda\OneDrive\Documents\Desktop\Vision\run_vision_silent.vbs"`
  - `WorkingDirectory`: `C:\Users\syeda\OneDrive\Documents\Desktop\Vision`
- **Live Launch Test (`os.startfile(desk_lnk)`):**
  - Observed `pythonw.exe` processes spawned:
    - `PID 26776`: `C:\Users\syeda\OneDrive\Documents\Desktop\Vision\.venv\Scripts\pythonw.exe C:\Users\syeda\OneDrive\Documents\Desktop\Vision\vision.py` (cwd: `...\Vision`)
    - `PID 18260`: `C:\Users\syeda\OneDrive\Documents\Desktop\Vision\.venv\Scripts\pythonw.exe C:\Users\syeda\OneDrive\Documents\Desktop\Vision\interface.py` (cwd: `...\Vision`)
  - Confirmed `data\logs\vision.log` recorded clean startup (`VISION starting up from C:\Users\syeda\OneDrive\Documents\Desktop\Vision (portable=False)`).
  - Terminated cleanly via `psutil` with zero orphaned `pythonw.exe` processes.
