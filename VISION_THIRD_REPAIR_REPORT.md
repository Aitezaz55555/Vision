# VISION — Third Repair Report

**Date:** 2026-12-07  
**Python Environment:** `.venv\Scripts\python.exe` (Python 3.13.7)

---

## 1. Root Causes, Files Changed & Exact Repairs

| Issue | Root Cause | File(s) Changed | Exact Repair Made |
|---|---|---|---|
| **1. WhatsApp Routing/Permissions Mismatch** | `modules/router.py` and `vision.py` used `whatsapp_call`, `whatsapp_message`, and `whatsapp_open_chat`, while `modules/security.py` registered `whatsapp_call_request`, `whatsapp_send_request`, and `whatsapp_open` — causing `check_permission()` to reject all 3 WhatsApp intents. | `modules/security.py`, `vision.py` | Updated `CAPABILITY_POLICY` and `_validate_intent_args()` to use the exact canonical intent names (`whatsapp_call` and `whatsapp_message` as `sensitive_confirmed`; `whatsapp_open_chat` as `external_network`), validating non-empty safe `contact` and non-empty `message`. Updated `_conf_intent_map` in `vision.py` (`"whatsapp_call" -> "whatsapp_call"`, `"whatsapp_send_message" -> "whatsapp_message"`). |
| **2. Windows Startup Launcher (`VisionAI_Startup.vbs`)** | `modules/startup.py:enable_startup()` generated `VisionAI_Startup.vbs` without `--background`, without `WriteLog` / `data\logs\launcher.log`, and with a `pythonwExe = "pythonw.exe"` system fallback. | `modules/startup.py` | Updated `enable_startup()` so `VisionAI_Startup.vbs` enforces `.venv\Scripts\pythonw.exe` / `.venv\pythonw.exe` (exiting `1` on missing `.venv`), logs to `data\logs\launcher.log`, and passes `--background` to `vision.py`. Preserved `run_vision_silent.vbs` and `run_vision.bat`. |
| **3. Genuine Monotonic Confirmation Timeout** | `ConversationContext.has_pending_confirmation()` used `time.time()` and silently discarded expired confirmations without notifying `TaskPlanner` or recording a distinct `timeout` outcome. | `modules/context.py`, `modules/task_planner.py`, `vision.py` | Added injectable monotonic `clock` (default `time.monotonic`) and monotonic `deadline` to `ConversationContext`; added `consume_expired_confirmation()`. On expiration, `process_command()` records `status="timeout"` in `TaskPlanner.complete_pending_confirmation()`, logs `confirm_timeout`, informs the user, and never executes the expired action or allows `resume` to skip it. |
| **4. Restart / Shutdown Outcome Verification** | `vision.py` marked `act == "restart"` as `completed` before running `subprocess.run(["shutdown", "/r", "/t", "3"], check=False)` and ignored nonzero exit codes or timeouts. | `modules/system.py`, `vision.py` | Updated `execute_shutdown(restart=..., timeout_sec=5.0)` to use `capture_output=True`, `text=True`, `timeout=5.0`, and explicit `returncode == 0` / `TimeoutExpired` / exception classification. Updated `vision.py` to execute `execute_shutdown(restart=(act == "restart"))` first and feed its actual outcome into `TaskPlanner`. |
| **5. Strict Outcome Classification** | `classify_executor_outcome()` treated arbitrary unrecognized strings as `completed`. | `modules/task_planner.py` | Kept structured dict precedence (`ok` / `status`), added `_SUCCESS_TEXT_RE` for explicit positive confirmations, and routed ambiguous/unrecognized strings to `"uncertain"` instead of `"completed"`. Added `restart\|shut\s*down\|call` to `_ACTION_VERB_RE`. |
| **6. Focused Regression Tests** | Needed dedicated tests for all 5 issues above. | `tests/test_third_repair.py` | Created `tests/test_third_repair.py` covering WhatsApp permitted/denied routing & execution, startup VBS generation, injectable monotonic confirmation timeout, mocked `shutdown` nonzero/timeout/0 outcomes, and strict outcome classification. |

---

## 2. Tests Executed & Categorization

### A. Independently Executed in This Pass (`.venv\Scripts\python.exe`, after final edit)
| Suite | Category | Result | Scope |
|---|---|---|---|
| `tests/test_third_repair.py` | **Software + Simulated** | **PASSED** | WhatsApp routing & permissions (3 permitted + 5 denied), startup VBS `--background`/`.venv`/`WriteLog`, injectable monotonic confirmation timeout, mocked `shutdown` nonzero/timeout/0, strict outcome classification |
| `tests/test_second_repair.py` (default mode) | **Software + Simulated** | **PASSED** | Planner confirmation lifecycle, direct `execute_intent` blocking, revalidation, canonical path & strict URL validation, fail-closed mutex |
| `tests/test_critical_repairs.py` | **Software + Simulated + Real Windows Process** | **PASSED** | Planner outcome/retry safety, deny-by-default security, cross-process mutex & launcher scoping |
| `tests/test_phase4_final_stabilization.py` | **Simulated + Offscreen HUD + Launcher Checks** | **PASSED** | Multi-step planner, audit log, HUD input bar key/cursor/selection & ROI render (`5.45 ms/frame`), launchers & mutex |
| `tests/test_phase1_chess_and_routing.py` | **Simulated (Temp SQLite)** | **PASSED** | Persistent chess engine, legality, restart persistence, router non-interference |
| `tests/test_phase7_integration.py` | **Software + Isolated Temp Dir** | **PASSED** | Log redaction, dependency validation, mutex, isolated `startup.py` generation, launcher portability |

### B. Inspected / Not Executed in This Pass
- `tests/test_phase2_memory.py` (touches real store backup)
- `tests/test_phase2_voice_reliability.py` (hardware-dependent microphone)
- `tests/test_phase2_windows_automation.py` (launches/closes Notepad & modifies desktop volume)
- `tests/test_phase3_integrations.py` (touches OS keyring / optional `--online`)
- `tests/test_phase4_tts.py` (physical audio playback)
- `tests/test_phase5_cv.py` (hardware-dependent webcam; MediaPipe 1.2.2 Python 3.13 issue unresolved)
- `tests/test_second_repair.py --real-windows` (was executed in the second repair pass; not re-run in this pass)

---

## 3. Regressions Discovered & Remaining Limitations

- **Regressions Discovered & Fixed:** None remaining (`_ACTION_VERB_RE` in `modules/task_planner.py` was missing `restart|shut\s*down|call` for compound splitting, which was fixed and verified).
- **Remaining Limitations:**
  - Webcam/MediaPipe (`mediapipe==1.2.2` on Python 3.13.7), offline neural STT (`faster-whisper` blocked by Smart App Control `WinError 4551`), and live Gmail/Outlook OAuth (`data/oauth/` unconfigured) remain unresolved/untested.
  - Physical desktop shortcut launch, physical Windows logon startup, real microphone/speaker barge-in, and live webcam tracking remain manual verification items.
