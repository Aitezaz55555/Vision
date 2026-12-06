# VISION — POST-PHASE-7 FAILURE INVESTIGATION (READ-ONLY FORENSIC AUDIT)

**Audit Date:** 2026-12-05  
**Mode:** Strictly read-only forensic audit. Zero source files modified, zero dependencies changed, zero processes terminated, zero Git operations performed.

---

## 1. Actual Project Directory & Git State

- **Working Directory / Git Root:** `C:\Users\syeda\OneDrive\Documents\Desktop\Vision` (**CONFIRMED** — `vision.__file__` and `interface.__file__` resolve to this exact directory)
- **Active Branch:** `main`
- **HEAD Commit:** `7c365ab5f220b9ddccf3c7eb5ba0a91e8d676f35`
- **All 7+ Reports Present:** `VISION_CODEBASE_AUDIT.md`, `VISION_PHASE1_REPAIR_REPORT.md` through `VISION_PHASE6_WEB_RESEARCH_REPORT.md`, and `VISION_FINAL_SYSTEM_REPORT.md` all exist in the project root (**CONFIRMED**).
- **Running Processes:** No `python`, `pythonw`, or `ollama` processes were running at inspection time (**CONFIRMED**).
- **Log File Check:** `data\logs\vision.log` does **not** exist yet (only `.gitkeep` from `11/10/2026`), confirming `vision.py` with Phase 7 logging has not been executed in a live desktop session since Phase 7 was written (**CONFIRMED**).

---

## 2. Actual Python Executable & Version

- **Executable:** `C:\Users\syeda\OneDrive\Documents\Desktop\Vision\.venv\Scripts\python.exe`
- **Python Version:** `3.13.7` (64-bit) (**CONFIRMED**)

---

## 3. Launcher Execution Analysis

- **`run_vision.bat`:** Uses `%~dp0`, activates `.venv`, runs lightweight Ollama HTTP probe, launches `python "%PROJECT_DIR%\vision.py"`.
- **`run_vision_portable.bat`:** Uses `%~dp0`, sets `VISION_PORTABLE=1`, activates `.venv`, launches `vision.py`.
- **`run_vision_silent.vbs` / `VISION AI.lnk`:** `VISION AI.lnk` in the project root targets `wscript.exe "C:\Users\syeda\OneDrive\Documents\Desktop\Vision\run_vision_silent.vbs"` with working directory `C:\Users\syeda\OneDrive\Documents\Desktop\Vision`, launching `.venv\Scripts\pythonw.exe vision.py`. Note: `C:\Users\syeda\Desktop\VISION AI.lnk` does not exist, and `VisionAI_Startup.vbs` in Windows Startup is not currently enabled (`False`).
- **`stop_vision.bat`:** Targets `vision.py` / `interface.py` via `psutil` cleanly.

---

## 4. Runtime Initialization Sequence

1. `vision.py:main()` -> `setup_logging()`, `validate_dependencies()`, `acquire_instance_lock()`, `open_interface()` (spawns `interface.py`), `start_reminder_scheduler()`, `start_vision()`.
2. `start_vision()` -> `init_whisper_async()`, `OllamaStarter` thread, `calibrate_microphone_once` thread, `HUDQueryPoller` thread, `audio_manager.start_standby_monitor()`, `keyboard_activation_listener` thread.
3. `first_boot` -> `audio_manager.pause_standby()` -> `speak(greeting)` -> `enter_active_mode()` -> `run_active_listening_loop()`.

---

## 5. Hand-Tracking Failure Root Cause (**CONFIRMED**)

Tracing `Camera init -> Frame capture -> MediaPipe init -> Landmark detection -> Gesture classification -> HUD`:
- **Stage A (Camera open):** Succeeds (`index 0`, `cv2.CAP_DSHOW`, `480x640`).
- **Stage B (Frame capture):** Succeeds (`~20 FPS`, `preview_frame` populated).
- **Stage C (MediaPipe initialization & Landmark detection):** **FAILS HERE.**
  - `modules/hand_tracking.py:_init_mediapipe()` calls `vision.HandLandmarker.create_from_options(opts)` with `mediapipe==1.2.2` on Python `3.13.7`.
  - `libmediapipe.dll` raises `ValueError: Unsupported running mode: 0` for **both** `RunningMode.VIDEO` (`ctype=2`) and `RunningMode.IMAGE` (`ctype=1`), caused by a `ctypes` struct layout mismatch (`MpHandLandmarkerOptionsC` / `MpBaseOptionsC`) inside `mediapipe 1.2.2`.
  - Consequently `self.detector` remains `None`, `hands_count` is always `0`, and zero landmarks or gestures reach the HUD.
  - Note: `git show HEAD:modules/hand_tracking.py` confirms `HEAD` (`7c365ab`) also used `HandLandmarker` + `RunningMode.VIDEO`; hand tracking broke when `.venv` was built on Python `3.13.7` with `mediapipe==1.2.2` (which also lacks `mp.solutions`).

---

## 6. Audio Failure Root Causes (**CONFIRMED**)

1. **Recognizer Calibration Disconnect (`vision.py:calibrate_microphone_once()` vs `modules/audio_manager.py`):**
   - `calibrate_microphone_once()` (`vision.py:385`) calibrates `vision.recognizer`, **never** `audio_manager.recognizer`!
   - `audio_manager.recognizer` retains `energy_threshold = 55` from `vision_config.json` with `dynamic_energy_threshold = True`.
   - In a normal room (ambient noise ~50–150), `energy_threshold = 55` causes `recognizer.listen()` inside `capture_and_transcribe()` to trigger immediately on room/fan noise, record up to `phrase_time_limit=10s`, upload noise to Google Speech, receive `empty_speech`, and loop—making voice listening appear unresponsive or stuck.
2. **No Working Offline STT Fallback (`modules/stt.py`):**
   - `faster-whisper` is not installed in `.venv` (`No module named 'faster_whisper'`).
   - `transcribe_sapi_fallback()` (`modules/stt.py:249`) creates a `SpInProcRecoContext` and calls `WaitForNotifyEvent(1500)`, then unconditionally returns `""` (still effectively a stub). All STT relies on Google Speech API.
3. **TTS Barge-In Factory Mismatch (`vision.py:591`):**
   - `tts_manager` is initialized with `microphone_factory=get_microphone` (legacy helper) instead of `audio_manager.get_microphone`.

---

## 7. Web Search Failure Root Causes (**CONFIRMED**)

1. **HUD Chat Overlay Truncates Multi-Line Research & Sources (`interface.py:draw_chat_history_overlay()`):**
   - `interface.py` draws each chat entry on **one single line** via `cv2.putText` and truncates at `max_chars = int(hist_w / (8.5 * K))` (~108 characters), discarding `\n` newlines and everything after 108 characters—so the entire `Sources:` section and multi-line researched answers are invisible in the HUD!
2. **Ollama Unavailable / 0 Models Pulled (**CONFIRMED**):**
   - `127.0.0.1:11434` is not running and `%USERPROFILE%\.ollama\models` / `OllamaModels\` have 0 models.
   - Because Ollama is unavailable, `research_and_answer()` outputs raw snippet concatenation (`Web search results (local AI synthesis unavailable): [1]...`), which is then truncated at 108 characters in the HUD.
3. **Live HTTP Search Itself Works in Backend (`modules/web_research.py`):**
   - Verified `search_bing_rss()`, `search_wikipedia()`, and `fetch_webpage_text()` succeed against live endpoints in `tests/test_phase6_web_research.py`, but their output is hidden by (1) and degraded by (2).

---

## 8. Phase Integration & Visual Appearance Findings

- **Why UI looks unchanged (**CONFIRMED**):** All phases obeyed *"Do not redesign the holographic interface"*, keeping the orb/layout identical, while `draw_chat_history_overlay()` still only shows 3 single-line truncated entries (`108` chars max).
- **Search `request_id` timing (`vision.py:1553`):** `execute_intent` for `search` calls `set_vision_state("response_ready", ...)` without `request_id` before `speak()`, and `request_id` is only attached after `speak()` returns in `process_command()`.

---

## 9. Severity Classification

| Severity | Finding | Classification |
|---|---|---|
| **CRITICAL** | `mediapipe==1.2.2` C-API `Unsupported running mode: 0` disables all hand tracking | **CONFIRMED** |
| **CRITICAL** | `interface.py:draw_chat_history_overlay()` truncates all answers & sources at ~108 chars / 1 line | **CONFIRMED** |
| **CRITICAL** | `calibrate_microphone_once()` calibrates `vision.recognizer` instead of `audio_manager.recognizer` (`energy_threshold=55` captures room noise) | **CONFIRMED** |
| **HIGH** | Ollama server stopped and `0` models installed (`llama3.2:1b` not pulled), forcing un-synthesized fallback | **CONFIRMED** |
| **MEDIUM** | `faster-whisper` absent and `transcribe_sapi_fallback()` returns `""` | **CONFIRMED** |
| **MEDIUM** | `vision.py` with Phase 7 logging not yet launched (`data\logs\vision.log` absent) | **CONFIRMED** |

---

## 10. Recommended Repair Order (Awaiting Approval)

1. **Fix HUD Chat Display (`interface.py:draw_chat_history_overlay`):** Add clean word-wrapping and multi-line rendering (within the existing translucent glass panel aesthetic) so full AI responses and clickable/readable `Sources:` are actually visible.
2. **Fix Audio Calibration & Recognizer Binding (`vision.py`, `modules/audio_manager.py`):** Calibrate `audio_manager.recognizer` directly, raise default `energy_threshold` floor (`>= 180` or calibrated `ambient * 1.5`), and pass `audio_manager.get_microphone` to `tts_manager`.
3. **Fix Hand Tracking (`modules/hand_tracking.py` / `.venv`):** Either install a verified compatible MediaPipe wheel (e.g., `mediapipe==0.10.x` on a supported Python ABI, or fix the `mediapipe` Tasks invocation if a pure-Python/ctypes workaround or OpenCV hand-contour fallback is desired) so 21-landmark detection runs live.
4. **Restore Local Ollama (`ollama serve` + `ollama pull llama3.2:1b`):** With user approval, start Ollama and pull `llama3.2:1b` so both chat and Phase 6 web research use real local LLM synthesis.
5. **Run a live desktop launch test (`run_vision.bat`)** and inspect `data\logs\vision.log` to verify end-to-end startup, voice, hand tracking, and web search in the real window.
