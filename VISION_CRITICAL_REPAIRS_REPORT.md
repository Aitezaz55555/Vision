# VISION — Critical & High-Priority Repairs Report (Codex Audit Remediation)

**Date:** 2026-12-07  
**Reference:** `VISION_CODEX_INDEPENDENT_AUDIT.md`  
**Python Environment:** `.venv\Scripts\python.exe` (Python 3.13.7)

---

## 1. Repaired Issues & Files Changed

| Stage | Issue Repaired | File(s) Modified / Created | Reason & Technical Fix |
|---|---|---|---|
| **Stage 1: Planner Safety** | False step completion & unsafe retries | `modules/task_planner.py` | Added `classify_executor_outcome()` to validate structured dicts and string responses (`completed`, `failed`, `uncertain`, `cancelled`). Restricted automatic retries (`max_attempts=2`) strictly to `IDEMPOTENT_READ_ONLY_INTENTS`; non-idempotent side-effecting intents execute at most once (`max_attempts=1`) and mark exceptions `uncertain`. Added post-step cancellation checks and explicit in-memory session scope documentation (no false cross-restart claim). |
| **Stage 2: Security** | Allow-by-default permission model & missing arg validation | `modules/security.py` | Replaced allow-by-default `check_permission()` with a deny-by-default `CAPABILITY_POLICY` registry. Unknown/unregistered intents are denied. Added `_validate_intent_args()` (path traversal/`..`, forbidden `C:\Windows`/`Program Files`, shell metacharacters, dangerous URL schemes, volume bounds `0..100`, email format), broadened `DANGEROUS_SHELL_RE`, and added JWT/Bearer redaction in `redact_sensitive()`. |
| **Stage 3: Windows Deployment** | Cross-process duplicate lock bug | `modules/instance_lock.py` | Fixed `CreateMutexW` + `GetLastError()` bug by using `ctypes.WinDLL("kernel32", use_last_error=True)` + `ctypes.get_last_error()`, which previously allowed a second `vision.py` instance to start under `pythonw.exe`. |
| **Stage 3: Windows Deployment** | Silent launcher error visibility | `run_vision_silent.vbs`, `create_shortcut.ps1` | Added `WriteLog` helper in `run_vision_silent.vbs` logging interpreter path, working dir, arguments, and `Err.Number`/`Err.Description` to `data/logs/launcher.log`; forwarded CLI args (`--background`); fixed misleading target printout in `create_shortcut.ps1`. |
| **Stage 3: Windows Deployment** | Overly broad process termination | `stop_vision.bat` | Scoped process termination to processes whose command line contains BOTH the exact project root (`os.path.normcase(os.path.abspath('.'))`) AND `vision.py` / `interface.py`. Added `--nopause` for automated testing. |
| **Stage 4: Testing** | Focused regression coverage | `tests/test_critical_repairs.py`, `tests/test_phase4_final_stabilization.py` | Added focused tests for planner outcome classification, non-idempotent retry prevention, deny-by-default capability checks, malformed args, alternate dangerous wording, and cross-process mutex locking. Updated Phase 4 test expectations to match strict security & idempotency rules. |

---

## 2. Test Execution & Results (Categorized Honestly)

All 9 suites below ran after the final edit using `.venv\Scripts\python.exe`:

### A. Automated Software Tests
- `tests/test_critical_repairs.py` (Section 2): **PASSED** — Unknown intents denied, alternate shell patterns (`cmd.exe /c`, `pwsh -c`, `certutil`, `&&`, backticks, `$()`) blocked, malformed args blocked, JWT/Bearer redaction verified.
- `tests/test_phase7_integration.py`: **PASSED** — Log redaction, dependency validation, startup `.vbs` generation, launcher portability.

### B. Simulated & Mocked Tests
- `tests/test_critical_repairs.py` (Section 1): **PASSED** — Planner false-success rejection, non-idempotent no-retry (`1` call), idempotent retry (`2` calls), mid-plan cancellation.
- `tests/test_phase4_final_stabilization.py` (Sections 1–2): **PASSED** — Multi-step planner, confirmation pause, security/audit log.
- `tests/test_phase1_chess_and_routing.py`: **PASSED** — Chess engine, legality, restart persistence (temp SQLite), router non-interference.
- `tests/test_phase2_memory.py`: **PASSED (10/10)** — SQLite memory CRUD & restart persistence (isolated temp files).
- `tests/test_phase3_integrations.py`: **PASSED** — Mocked YouTube, Gmail, Outlook, URL sanitization, router intents, and Windows DPAPI vault.

### C. Real Windows Execution Tests
- **Real VBS Silent Launch, Duplicate-Instance Prevention & Scoped Shutdown (executed outside sandbox):**
  - Launched `wscript.exe run_vision_silent.vbs --background`: verified `pythonw.exe` started (`count=2`: venv shim + Python 3.13.7) and logged fresh timestamps in `data/logs/launcher.log` and `data/logs/vision.log`.
  - Launched a second `wscript.exe run_vision_silent.vbs --background`: verified `pythonw.exe` count remained `2` and `vision.log` recorded `"Another VISION instance is already running. Exiting cleanly."`.
  - Ran `stop_vision.bat --nopause`: verified `[OK] Stopped 4 VISION process(es) scoped to c:\users\syeda\onedrive\documents\desktop\vision` and `pythonw.exe` count dropped to `0`.
- `tests/test_critical_repairs.py` (Section 3): **PASSED** — Cross-process `acquire_instance_lock` test with real child Python process.
- `tests/test_phase4_final_stabilization.py` (Sections 3–4): **PASSED** — HUD input bar key/cursor/selection/hit-test & ROI render (`4.67 ms/frame` on 1280×800), launchers & mutex.
- `tests/test_phase2_windows_automation.py`: **PASSED** — Real Notepad launch/detect/close, volume (`36%`), safe folder creation. (Note: `switch_to_application` returned `ok=False` inside the sandboxed process due to Win32 handle isolation `WinError 1400`.)

### D. Physical Hardware Tests
- `tests/test_phase2_voice_reliability.py` (Test 1): **PASSED** — Real microphone capture on `[1] Microphone (Realtek(R) Audio)`.
- `tests/test_phase4_tts.py`: **PASSED** — Real SAPI COM synthesis, playback, and programmatic barge-in.

### E. Live Online Integration Tests
- Not re-run during this repair pass (`test_phase3_integrations.py --online` passed in Phase 3 for live YouTube & Bing RSS; live Gmail/Outlook OAuth remains unconfigured).

---

## 3. Unresolved Issues & Remaining Manual Tests

### Unresolved Issues
1. **Webcam / MediaPipe (`mediapipe==1.2.2` on Python 3.13.7):** `test_phase5_cv.py` was not re-run (no webcam accessible in this environment; `ctypes` ABI workaround remains unverified on live camera frames).
2. **Offline Neural STT (`faster-whisper`):** Blocked on this Windows 11 host by Smart App Control (`WinError 4551` on `ctranslate2`); Google STT + Windows SAPI offline fallback remain active.
3. **Live Gmail / Outlook OAuth:** No OAuth client credentials exist in `data/oauth/` yet.

### Remaining Manual Tests (Require Human / Desktop Interaction)
1. Double-click `VISION AI.lnk` on your Desktop (`C:\Users\syeda\OneDrive\Documents\Desktop\VISION AI.lnk`) and confirm the HUD appears and microphone activates.
2. Physically test **double-clap** activation from standby, **wake phrase** (`"Hey Vision"`), **voice barge-in** (`"Stop"` while Vision speaks), and **speaker enrollment/identification** with your real voice.
3. Test **webcam hand tracking** (`test_phase5_cv.py` or HUD camera PiP) with a live camera and visible hand.
4. Test **HUD text input** interactively (mouse click mid-text, Shift+Arrow selection, Ctrl+A/C/X/V, Shift+Enter).
5. Configure `data/oauth/gmail_credentials.json` / `outlook_credentials.json` and test live OAuth read + confirmed send.
