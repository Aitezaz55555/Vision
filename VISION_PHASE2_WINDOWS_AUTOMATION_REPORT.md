# VISION — Phase 2 Continuation Report: Windows Automation & Application Control

**Date:** 2026-12-07  
**Python Environment:** `.venv\Scripts\python.exe` (Python 3.13.7)

---

## 1. Files Modified & Created

- **Modified:**
  - `modules/apps.py` — Added `is_application_running()`, `switch_to_application()`, and `open_project_in_vscode()` using `psutil`, Win32 window focus (`modules/app_automation.py`), and `subprocess.Popen(..., shell=False)`.
  - `modules/files.py` — Added `create_safe_folder()` (path-safety checks, duplicate handling, `PermissionError` handling) and pruned heavy/irrelevant directories (`.git`, `.venv`, `venv`, `node_modules`, `__pycache__`) during `find_files_matching()`.
  - `modules/router.py` — Added natural-language routing for `open_project_vscode` (placed before generic file search so `"open my Vision project in VS Code"` routes accurately), `check_app_running`, `switch_app`, `create_folder`, and `clarify_action` for ambiguous bare commands (`"open"`, `"close"`, `"switch to"`).
  - `modules/__init__.py` — Added lazy exports for `is_application_running`, `switch_to_application`, `open_project_in_vscode`, and `create_safe_folder`.
  - `vision.py` — Wired `switch_app`, `check_app_running`, `open_project_vscode`, `create_folder`, and `clarify_action` in `execute_intent()`.
- **Created:**
  - `tests/test_phase2_windows_automation.py` — Automated verification suite separating **Real Windows Execution** from **Simulated / Safety** tests.
  - `VISION_PHASE2_WINDOWS_AUTOMATION_REPORT.md` — This completion report.

---

## 2. Actual Tests Executed & Results

All tests ran after the final edit using `.venv\Scripts\python.exe`:

### A. Real Windows Desktop Execution
| Test | Result | Observed Evidence |
|---|---|---|
| `test_phase2_windows_automation.py` (Test 1) | **PASSED** | Launched `notepad`, verified `is_application_running("notepad") == True`, closed `notepad`, verified `is_application_running("notepad") == False`. Note: `switch_to_application("notepad")` returned `ok=False` inside the sandboxed process due to Win32 `SetForegroundWindow` handle isolation (`Invalid window handle`). |
| `test_phase2_windows_automation.py` (Tests 2–3) | **PASSED** | Enumerated windows (`list_open_windows()`), read RAM & system summary, verified `get_volume_level()` (`34%`) and non-destructive `control_volume("set", 34)`. |
| `test_phase2_windows_automation.py` (Test 4) | **PASSED** | Created `StudyNotes` folder in isolated temp directory and handled duplicate folder creation gracefully. |

### B. Simulated / Safety / Regression Tests
| Test Suite | Result | Scope |
|---|---|---|
| `test_phase2_windows_automation.py` (Test 5) | **PASSED** | Unknown app rejection, forbidden `C:\Windows\System32` / `..` path blocking, ambiguous command clarification (`"open"`, `"close"`, `"switch to"`), natural-language routing (`open_project_vscode`, `switch_app`, `check_app_running`, `create_folder`, `window_minimize`, `shutdown_request`) |
| `test_phase1_chess_and_routing.py` | **PASSED** | Phase 1 chess & router non-interference |
| `test_phase2_memory.py` | **PASSED (10/10)** | SQLite memory CRUD & restart persistence |
| `test_phase2_voice_reliability.py` | **PASSED** | Real mic hardware capture + simulated disconnect/STT/speaker ID/dedup |
| `test_phase7_integration.py` | **PASSED** | Logging redaction, diagnostics, single-instance lock, startup `.vbs`, launcher portability |

---

## 3. Known Limitations & Remaining Manual Verification

- **Window Focusing Inside Sandbox:** `SetForegroundWindow` (`switch_to_application`) could not bring Notepad's window to the foreground from within the sandboxed test process (`WinError 1400: Invalid window handle`); it must be verified in a normal desktop session.
- **Remaining Manual Tests (Desktop Session):**
  1. Say or type `"Open my Vision project in VS Code"` and verify VS Code opens `C:\Users\syeda\OneDrive\Documents\Desktop\Vision`.
  2. With Chrome and Notepad open, say `"Switch to Chrome"` and `"Minimize this window"` to verify live foreground window switching/minimization.
  3. Say `"Take a screenshot"` and confirm a PNG is saved in `data/screenshots/`.
  4. Say `"Create a folder named StudyNotes"` and verify it appears on your Desktop.
