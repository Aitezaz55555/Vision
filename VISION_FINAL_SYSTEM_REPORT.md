# VISION — FINAL SYSTEM ARCHITECTURE & STABILITY REPORT (PHASE 7)

**Date:** 2026-12-05  
**Platform:** Windows 11, Python 3.13.7 (64-bit)  
**Git State:** Branch `main`, base HEAD `7c365ab`. All Phases 1–7 and pre-existing local repairs preserved; nothing pushed to GitHub.

---

## 1. Final Application Architecture

VISION runs as a two-process Windows desktop assistant:
- **Backend (`vision.py`):** Single-instance mutex (`VisionAI_Assistant_SingleInstance_Mutex`), centralized rotating logger (`modules/diagnostics.py`), serialized HUD/voice request worker (`_hud_command_queue`), deterministic intent router (`modules/router.py`), authoritative SQLite memory (`modules/memory_db.py`), local Ollama AI (`modules/chat.py`), single-owner microphone & clap/wake coordinator (`modules/audio_manager.py`, `modules/clap.py`, `modules/stt.py`), streaming TTS + barge-in (`modules/tts_stream.py`), and modular web research (`modules/web_research.py`).
- **Frontend (`interface.py`):** Separate OpenCV holographic HUD reading atomic `data/vision_state.json`, queuing typed requests atomically to `data/requests/`, and running webcam/hand-tracking in a dedicated background worker (`modules/hand_tracking.py`).

---

## 2. Startup and Shutdown Lifecycle

1. **Startup (`main()` -> `start_vision()`):** Initializes `setup_logging()`, validates dependencies, acquires single-instance mutex, launches `interface.py`, starts reminder scheduler, starts `user_query_poller()` (clearing stale requests), starts `AudioInputManager` standby monitor, greets user, and enters active listening.
2. **Shutdown (`shutdown_app()`):** Stops `tts_manager` (halting playback, quitting mixer, cleaning temp files), stops `audio_manager` (closing streams, terminating shared PyAudio), terminates `interface_proc`, releases instance mutex.

---

## 3. Launcher Descriptions

- **`run_vision.bat`:** Dynamically resolves `%~dp0`, activates `.venv`, performs a lightweight HTTP Ollama check (no longer imports full `vision.py` in a throwaway process), and launches `vision.py`.
- **`run_vision_portable.bat`:** Verifies drive writability, sets `VISION_PORTABLE=1`, optionally configures `OLLAMA_MODELS` to `OllamaModels\`, and launches `vision.py`.
- **`run_vision_silent.vbs`:** Dynamically resolves `.venv\Scripts\pythonw.exe` relative to script directory (hardcoded `%USERPROFILE%\Downloads\Vision` path removed) and launches `vision.py` windowlessly.
- **`manage_startup.bat` / `modules/startup.py`:** Enables/disables per-user Windows Startup VBScript without admin rights or duplicate entries.
- **`stop_vision.bat`:** Uses `psutil` to gracefully `terminate()` (then `kill()` after 2.5s) ONLY Python processes running `vision.py` or `interface.py` (removed unsafe `taskkill /F /IM pythonw.exe`).

---

## 4. Portable Mode Architecture

All paths resolve dynamically from `SCRIPT_DIR` / `Path(__file__).resolve().parent.parent` with zero hardcoded usernames. Handles paths with spaces and OneDrive redirection.
- **Application files:** `vision.py`, `interface.py`, `modules/`
- **Configuration:** `vision_config.json`
- **Persistent memory:** `data/vision_memory.db` (authoritative SQLite), `data/memory.json` (legacy), `data/backups/`
- **Logs:** `data/logs/vision.log` (rotating 2 MB x 3 backups)
- **Temporary files:** `%TEMP%\vision_tts_*`, `%TEMP%\vision_interrupt.flag`
- **AI model storage:** `%USERPROFILE%\.ollama\models` or `OllamaModels\` in portable mode

---

## 5. Dependency Requirements (`requirements.txt`)

`SpeechRecognition`, `PyAudio`, `opencv-python`, `numpy`, `ollama`, `edge-tts`, `mediapipe`, `certifi`, `pygame`, `psutil`, `pywin32` (Windows). Optional: `faster-whisper`.

---

## 6. Logging, Diagnostics & Error Recovery (`modules/diagnostics.py`)

- `setup_logging()` writes timestamped logs to `data/logs/vision.log` with automatic redaction of `password`, `api_key`, `token`, and `sk-...` keys, plus `sys.excepthook` and `threading.excepthook`.
- Standalone read-only diagnostic command: `.venv\Scripts\python.exe -m modules.diagnostics --hardware`.
- Component isolation: failures in microphone, webcam, TTS, web search, memory DB, or Ollama are reported truthfully without crashing the application or hiding AI text responses.

---

## 7. Integration Test Results (Phases 1–7)

- **Automated & Hardware Suites Executed:**
  - `tests/test_phase7_integration.py` (logging/redaction in space-containing path, diagnostics, single-instance mutex, isolated startup automation, launcher safety): **PASSED**
  - `tests/test_phase1_text_chat.py` (text chat, TTS independence, atomic mailbox, live Ollama disconnected check): **PASSED**
  - `tests/test_phase2_memory.py` (SQLite memory CRUD, updates, corrections, confirmed clear, DB failure degradation): **PASSED**
  - `tests/test_phase3_audio_input.py` (real mic capture/pause/resume/shutdown, clap, wake-word, STT states): **PASSED**
  - `tests/test_phase4_tts.py` (real SAPI/Edge-TTS/Pygame playback, `WinError 32`-free interruption, cleanup): **PASSED**
  - `tests/test_phase5_cv.py` (real webcam `20.3 FPS`, camera disconnect, synthetic 21-landmark gestures, HUD render): **PASSED**
  - `tests/test_phase6_web_research.py` (live Bing RSS & Wikipedia search, live `docs.python.org` fetch, follow-ups): **PASSED**

---

## 8. Known Limitations & Remaining Risks

1. **Ollama Model Not Pulled:** `llama3.2:1b` is not yet pulled on this machine (`ollama pull llama3.2:1b` required for live local LLM inference).
2. **MediaPipe 1.2.2 C-API Bug:** `mediapipe==1.2.2` fails `HandLandmarker.create_from_options` with `Unsupported running mode: 0`; live webcam preview works (`20.3 FPS`), while live 21-landmark detection awaits a compatible MediaPipe wheel.
3. **Offline STT:** `faster-whisper` is not installed in `.venv`; live STT uses Google Speech (`en-IN` -> `en-US` -> `en-GB`).

---

## 9. Manual Verification Steps

1. Start Ollama (`ollama serve`) and ensure `ollama pull llama3.2:1b` has been run.
2. Double-click `run_vision.bat` (or `run_vision_silent.vbs` for windowless launch).
3. Test typed chat (`Hello Vision`), memory (`Remember that I prefer concise explanations`), web search (`Search for the official documentation of MediaPipe`), voice/double-clap, and `stop_vision.bat`.
4. Run `.venv\Scripts\python.exe -m modules.diagnostics --hardware` anytime to inspect system health without touching user data.
