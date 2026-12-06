# VISION — PHASE 4 TTS, SPEAKER PLAYBACK & INTERRUPTION REPORT

**Date:** 2026-12-03  
**Environment:** Windows 11, Python 3.13.7 (64-bit), `.venv\Scripts\python.exe`, `pygame 2.6.1`, `edge-tts 7.3.1`, Windows SAPI/OneCore.  
**Git State:** Branch `main`, base HEAD `7c365ab`. Phases 1–3 and pre-existing uncommitted changes preserved; nothing pushed to GitHub.

---

## 1. Original TTS Architecture

- `StreamingTTSManager` in `modules/tts_stream.py` orchestrated sentence-level synthesis (`edge_tts` primary, `synthesize_sapi_direct` + `synthesize_offline_windows` fallbacks), `pygame.mixer.music` playback (with PowerShell `MediaPlayer` fallback), and barge-in listeners (`_keyboard_monitor` for `ESC` / `vision_interrupt.flag`, `_voice_monitor` via `audio_lock`).
- `vision.py` held a global `tts_manager` instance passed into `stream_conversational_response()` and `speak()`.

---

## 2. Root Causes Discovered

1. **Worker-Thread COM Initialization Missing in `synthesize_sapi_direct()`:** `_synthesizer_worker` runs on a background `threading.Thread` and invoked `win32com.client.Dispatch("SAPI.SpVoice")` without `pythoncom.CoInitialize()`, risking COM initialization failures on worker threads.
2. **`WinError 32` Race Condition During Interruption (Reproduced in Testing):** `interrupt()` previously called `_cleanup_all_temp_files()` immediately while `_synthesizer_worker` was still writing an in-flight `.mp3` via `edge_tts`, AND `speak_stream()` did not join `synth_thread` in `finally:`, leaving locked temp files behind.
3. **Silent Edge-TTS & Cleanup Errors:** `_synthesize_sentence()` swallowed Edge-TTS exceptions without recording diagnostics; `_cleanup_temp_file()` silently discarded `PermissionError`.
4. **PowerShell Fallback Disposal:** `MediaPlayer` fallback did not call `$m.Stop(); $m.Close()` or `proc.wait()` after `proc.terminate()`.
5. **No Utterance Serialization or Shutdown Hook:** Concurrent `speak_stream()` calls could overlap, `SPEAKING` could be emitted before playback began, and `shutdown_app()` did not shut down `tts_manager` or `pygame.mixer.quit()`.

---

## 3. Files Modified / Created

- **Modified:** `modules/tts_stream.py`, `vision.py`, `interface.py`
- **Created:** `tests/test_phase4_tts.py`, `VISION_PHASE4_TTS_REPORT.md`

---

## 4. Functions Modified / Added

- **`modules/tts_stream.py`:** `synthesize_sapi_direct()`, `StreamingTTSManager.__init__()`, `_ensure_pygame_initialized()`, `_set_state()`, `_create_temp_audio_file()`, `_cleanup_temp_file()`, `_cleanup_all_temp_files()`, `_synthesize_sentence()`, `interrupt()`, `shutdown()` (new), `_play_single_file()`, `speak_stream()`
- **`vision.py`:** `set_vision_state()`, `_tts_state_callback()`, `shutdown_app()`
- **`interface.py`:** `draw_holographic_input_bar()`

---

## 5. TTS Engine and Fallback Behavior

- **Primary:** Microsoft Edge-TTS (`edge_tts.Communicate`, configurable `edge_timeout=8.0s`).
- **Offline Fallback 1 (Verified):** In-process Windows SAPI (`synthesize_sapi_direct` with `pythoncom.CoInitialize()` / `CoUninitialize()`).
- **Offline Fallback 2:** PowerShell WinRT OneCore / `System.Speech` (`synthesize_offline_windows`).
- **Failure Handling:** If all engines fail, `last_error` records the exact cause, `TTS ERROR` is emitted to the HUD, and Phase 1 text responses remain visible.

---

## 6. Playback Architecture

- **Primary:** `pygame.mixer.music` (`44100 Hz`, `-16`, `2 ch`, `2048` buffer). `SPEAKING` is emitted **only after** `pygame.mixer.music.play()` succeeds.
- **Fallback:** Windows `System.Windows.Media.MediaPlayer` with explicit `try/finally { $m.Stop(); $m.Close() }` and `proc.wait(timeout=1.5)` on termination.
- **Serialization:** `_speech_lock` guarantees only one utterance plays at a time; if a newer response arrives while playing, `interrupt("superseded by newer response")` halts the old utterance first.

---

## 7. Audio Resource Ownership

- `tts_manager` shares `vision.audio_lock` (`RLock`) with `AudioInputManager` (Phase 3).
- `_voice_monitor()` acquires `audio_lock` non-blockingly (`blocking=False`) so it never fights active STT capture, and joins cleanly (`timeout=0.45s`) in `speak_stream()`'s `finally:` block.
- `shutdown_app()` calls `tts_manager.shutdown()` (stopping playback, quitting `pygame.mixer`, sweeping temp files) followed by `audio_manager.shutdown()`.

---

## 8. Interruption Implementation

- Supports `ESC` key (`_keyboard_monitor`), HUD `[■ STOP]` (`vision_interrupt.flag` + `trigger_barge_in()`), and `STRICT_STOP` voice keywords (`_voice_monitor`).
- `interrupt()` sets `cancel_event`, clears `is_playing`, calls `pygame.mixer.music.stop()` + `pygame.mixer.music.unload()`, plays `play_interrupt_cue()`, and emits `SPEECH INTERRUPTED`.
- `speak_stream()` joins `synth_thread` before draining `audio_queue` and cleaning up all temp files, eliminating `WinError 32`.

---

## 9. Temporary-File Cleanup Changes

- Unique filenames: `vision_tts_<pid>_<uuid>.mp3`/`.wav` in `%TEMP%`.
- `_cleanup_temp_file()` retries up to 4 times (40 ms apart) and logs any remaining error instead of swallowing it.
- Verified `len(mgr.active_temp_files) == 0` after normal playback, failed playback, interrupted playback, and shutdown.

---

## 10. Tests Performed and Exact Results (`tests/test_phase4_tts.py`)

| Category | Test | Type | Result | Details |
|---|---|---|---|---|
| **A. Generation** | Empty text, SAPI COM on worker thread, short/long multi-sentence Edge-TTS, Edge-TTS disabled -> SAPI fallback, all engines failing -> `TTS ERROR` | **Real SAPI/Edge + Simulated Failure** | **PASSED** | SAPI WAV > 1 KB on worker thread; offline fallback played cleanly; `TTS ERROR` emitted on total failure |
| **B. Playback** | Real Pygame mixer multi-sentence playback; simulated playback failure | **Real Pygame/Speaker + Simulated Failure** | **PASSED** | Real audio played & unloaded; failure reported without crash |
| **C. Cleanup** | Temp file cleanup after normal, failed, and interrupted playback | **Real Filesystem** | **PASSED** | Zero `WinError 32`; `active_temp_files == []` |
| **D. Interruption** | Interrupt mid-stream (`0.35s`), cleanup, immediate re-speak | **Real Playback + Thread Interrupt** | **PASSED** | Stopped promptly, cleaned temp files, next utterance played cleanly |
| **E. Integration** | Phase 1 text preserved when `speak_stream` raises `RuntimeError` | **Integrated** | **PASSED** | `result` preserved, `tts_error` populated separately |
| **F. Stability** | `mgr.shutdown()` during lifecycle | **Real** | **PASSED** | `_shutdown_requested=True`, mixer quit, 0 temp files |

---

## 11. Tests Not Performed

- Live acoustic voice-keyword barge-in (`"stop"` spoken aloud into the physical microphone while laptop speakers are playing TTS audio).
- Extended multi-hour soak test.

---

## 12. Remaining Limitations & Known Risks

- Acoustic echo cancellation is not implemented in software; in noisy rooms, laptop speaker output could affect `_voice_monitor` sensitivity unless `STRICT_STOP` keywords are spoken clearly.
- Live Ollama + TTS end-to-end requires `ollama pull llama3.2:1b` by the user.

---

## 13. Git Diff Summary

- Modified: `modules/tts_stream.py`, `vision.py`, `interface.py`
- Added: `tests/test_phase4_tts.py`, `VISION_PHASE4_TTS_REPORT.md`

---

## 14. Manual Testing Instructions

1. Run `.venv\Scripts\python.exe vision.py` (or `run_vision.bat`).
2. Verify startup greeting plays audibly with HUD pill transitioning `TTS INITIALIZING` -> `GENERATING SPEECH` -> `SPEAKING` -> `PLAYBACK COMPLETE` -> `MIC ACTIVE`.
3. Click `[■ STOP]` or press `ESC` while VISION is speaking and verify immediate cutoff (`SPEECH INTERRUPTED`) and return to listening.
4. Disconnect internet and ask a question/command to verify automatic offline SAPI speech fallback.
