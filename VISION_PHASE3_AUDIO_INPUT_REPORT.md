# VISION — PHASE 3 AUDIO INPUT, WAKE-WORD, DOUBLE-CLAP & STT REPORT

**Date:** 2026-12-03  
**Environment:** Windows 11, Python 3.13.7 (64-bit), `.venv\Scripts\python.exe`, Physical Mic `[1] Microphone (Realtek(R) Audio)`.  
**Git State:** Branch `main`, base HEAD `7c365ab`. Pre-existing uncommitted repairs plus Phase 1 and Phase 2 changes preserved; nothing pushed to GitHub.

---

## 1. Original Microphone Architecture

Previously, microphone ownership was split across four independent paths:
1. `calibrate_microphone_once()` opened `PersistentMicrophone` (16 kHz) under `audio_lock`.
2. `wake_word_background_listener()` repeatedly called `listen_for_wake_word()` -> `safe_listen(mode="wake")` -> `PersistentMicrophone` (16 kHz) under `audio_lock` and silently discarded exceptions.
3. `ClapDetector._run_loop()` opened a **second, independent** 44.1 kHz PyAudio stream *without* `audio_lock`, and `pause()` only called `stop_stream()` while leaving the stream handle open.
4. `run_active_listening_loop()` called `safe_listen(mode="command")` -> `PersistentMicrophone` (16 kHz), while `StreamingTTSManager._voice_monitor()` also opened `PersistentMicrophone` during TTS playback.

---

## 2. Root Causes Discovered

1. **Simultaneous Competing PyAudio Streams:** In standby (`monitoring`), `ClapDetector` (44.1 kHz) and `wake_word_background_listener` (16 kHz) opened two concurrent input streams on the same physical microphone.
2. **Incomplete Stream Release on `pause()`:** `ClapDetector.pause()` left its PyAudio stream open (`stop_stream()` only), preventing clean exclusive handoff to active STT capture.
3. **Invalid Device Index Not Recovered on Open:** `get_microphone()` only caught errors in `__init__()`, whereas PyAudio raises device-index errors inside `__enter__()` (`self.audio.open(...)`).
4. **Wake-Word Substring False Positives & CPU/API Waste:** `is_wake_phrase()` used `"vision" in text` (matching `"television"`, `"revision"`), and `wake_word_background_listener()` silently swallowed mic errors and spammed Google Speech on ambient noise.
5. **Sticky Whisper Failure & Silent STT Errors:** `init_whisper_async()` set `_whisper_failed = True` permanently; `transcribe_audio()` hid network/timeout/model-unavailable diagnostics behind `("", "none")`.
6. **Missing PortAudio Shutdown Cleanup:** `shutdown_app()` never terminated `_shared_pyaudio`.
7. **Voice Commands Bypassed Phase 1 Request Queue:** `run_active_listening_loop()` called `process_command()` directly without a `request_id` or the Phase 1 serialized `_hud_command_queue`.

---

## 3. Files Modified / Created

- **Created:** `modules/audio_manager.py` (`AudioInputManager`, `is_wake_phrase`)
- **Created:** `tests/test_phase3_audio_input.py`
- **Modified:** `modules/clap.py`, `modules/stt.py`, `vision.py`, `interface.py`

---

## 4. Functions Modified / Added

- **`modules/audio_manager.py`:** `AudioInputManager` (`resolve_device`, `get_microphone`, `_open_standby_stream`, `_close_standby_stream`, `start_standby_monitor`, `pause_standby`, `resume_standby`, `_standby_loop`, `_check_wake_buffer`, `capture_and_transcribe`, `shutdown`), `is_wake_phrase()`
- **`modules/clap.py`:** `ClapDetector.__init__()`, `reset_state()`, `process_pcm_chunk()`, `pause()`, `resume()`, `stop()`, `_open_stream()`, `_cleanup_stream()`, `_run_loop()`
- **`modules/stt.py`:** `terminate_shared_pyaudio()`, `PersistentMicrophone.__enter__()`, `init_whisper_async()`, `get_whisper_status()`, `transcribe_google_cascade_detailed()`, `transcribe_sapi_fallback()`, `transcribe_audio_detailed()`, `transcribe_audio()`
- **`vision.py`:** `set_vision_state()`, `on_wake_word_detected()`, `safe_listen()`, `shutdown_app()`, `run_active_listening_loop()`, `_command_worker_loop()`, `submit_voice_command()`, `start_vision()`
- **`interface.py`:** `draw_holographic_input_bar()` (truthful status pills)

---

## 5. Audio Ownership Architecture After Repair

- `AudioInputManager` is the **single hardware owner**:
  - **Standby (`monitoring`):** Opens **ONE** 16 kHz mono `paInt16` (`512`-frame / ~32 ms) stream under `audio_lock`. Each chunk feeds `ClapDetector.process_pcm_chunk()` AND an energy-gated speech buffer for `"Hey Vision"` wake-word verification.
  - **Active Capture (`capture_and_transcribe`):** Calls `pause_standby()` (which closes the standby stream completely), acquires `audio_lock`, opens `PersistentMicrophone`, verifies `source.stream is not None` before emitting `MIC ACTIVE`, captures the utterance, transcribes via `transcribe_audio_detailed()`, and emits `SPEECH DETECTED` -> `TRANSCRIBING` -> `TRANSCRIPTION COMPLETE` (or `MIC ERROR`).
  - **Shutdown:** `shutdown_app()` calls `audio_manager.shutdown()`, stopping threads, closing streams, and calling `terminate_shared_pyaudio()`.

---

## 6. Clap Detection Changes

- Added `ClapDetector.process_pcm_chunk(raw_pcm, now=None)` so standby mode runs on the single unified 16 kHz stream without opening a second stream.
- Configured default `cooldown=1.20s`, `debounce=0.10s`, `min_interval=0.12s`, `max_interval=0.85s`, `crest_min=2.4`.
- `pause()` now closes any standalone hardware stream; `resume()` resets clap counters cleanly.

---

## 7. Wake-Word Detection Changes

- Replaced the competing `wake_word_background_listener` stream with energy-gated speech buffering on the unified `AudioInputManager` stream (requires sustained speech >= 192 ms above adaptive floor with low crest factor, ignoring single claps and silence).
- Fixed `is_wake_phrase()` to use word-boundary regexes so `"television"` or `"revision"` do not false-trigger `"vision"`.

---

## 8. STT Changes

- `PersistentMicrophone.__enter__()` automatically falls back to the system default input device if a configured `device_index` fails to open.
- `init_whisper_async()` supports retry cooldown (`60s`) and `force=True`, and exposes diagnostics via `get_whisper_status()`.
- Implemented real `SpFileStream` + `SpInProcRecoContext` attempt in `transcribe_sapi_fallback()` (with safe cleanup).
- Added `transcribe_audio_detailed()` returning structured `status` (`ok`, `empty_speech`, `network_error`, `model_unavailable`, `timeout`, `error`) and `error` details.
- Connected voice transcriptions to `submit_voice_command()` -> Phase 1 `_hud_command_queue` with `request_id` (`voice_...`) and 1.2s duplicate suppression.

---

## 9. Dependencies and Configuration Changes

- Zero new dependencies installed; existing `.venv` (Python 3.13.7, `PyAudio 0.2.14`, `SpeechRecognition 3.17.0`, `pygame 2.6.1`) preserved.
- `faster-whisper` remains absent from `.venv` (offline Whisper reports `No module named 'faster_whisper'` cleanly via `get_whisper_status()` without crashing).

---

## 10. Tests Performed and Exact Results (`tests/test_phase3_audio_input.py`)

| Category | Test | Type | Result | Details |
|---|---|---|---|---|
| **A. Microphone** | Device resolve & live 1024-sample capture | **Real Hardware** | **PASSED** | Device `[1] Microphone (Realtek(R) Audio)`, 2048 bytes, RMS=0.47, Peak=1 |
| **A. Microphone** | Standby open -> pause (close) -> resume (reopen) -> shutdown -> reinit | **Real Hardware** | **PASSED** | Stream closed on pause, reopened on resume, `_shared_pyaudio is None` on shutdown |
| **B. Clap** | Single clap, double clap, out-of-window, steady speech, noise, cooldown | **Simulated PCM** | **PASSED** | 0 false triggers on speech/noise/single/out-of-window; 1 trigger on double-clap; cooldown blocked repeat |
| **C. Wake-Word** | `"Hey Vision"`, `"vision"`, `"hey visions"`, `"television show"`, `"revision notes"` | **Unit** | **PASSED** | True positives matched; `"television"`/`"revision"` rejected |
| **D. STT** | Empty/unintelligible, network+no-Whisper, timeout, short/long/paused sentences, Whisper status | **Simulated Recognizer** | **PASSED** | Verified `empty_speech`, `model_unavailable`, `timeout`, `ok`, and `get_whisper_status()` |
| **E/F. Integration** | Voice -> `submit_voice_command` -> Phase 2 recall + duplicate suppression + `MIC ERROR` state | **Integrated (mocked Ollama)** | **PASSED** | Retrieved `concise explanations`; blocked duplicate; `MIC ERROR` written on disconnect |

---

## 11. Tests Not Performed Because Hardware/Live Input Was Unavailable

- Live spoken human voice phrases (`"Hey Vision"` and spoken sentences) into the physical microphone through Google Speech Recognition (requires live acoustic speech in the room + active internet).
- Live physical acoustic double-clap by hand in front of the laptop microphone.

---

## 12. Remaining Limitations & Known Risks

- **Offline STT:** `faster-whisper` is not installed in `.venv` (`No module named 'faster_whisper'`), so live STT currently relies on Google Speech (`en-IN` -> `en-US` -> `en-GB`) requiring internet access.
- **TTS / Speaker Playback (Phase 4):** Intentionally untouched in Phase 3; `StreamingTTSManager._voice_monitor()` barge-in behavior will be reviewed in Phase 4.

---

## 13. Git Diff Summary

- Created: `modules/audio_manager.py`, `tests/test_phase3_audio_input.py`, `VISION_PHASE3_AUDIO_INPUT_REPORT.md`
- Modified: `modules/clap.py`, `modules/stt.py`, `vision.py`, `interface.py`

---

## 14. Instructions for Manually Testing VISION

1. Launch VISION using `run_vision.bat` (or `.venv\Scripts\python.exe vision.py`).
2. Observe the HUD status pill transition: `MIC INITIALIZING` -> `MIC ACTIVE` (after startup greeting).
3. Speak `"What explanation style do I prefer?"` or `"Hello Vision"` and verify `SPEECH DETECTED` -> `TRANSCRIBING` -> `TRANSCRIPTION COMPLETE` -> chat history update.
4. Wait for standby (`CLAP & WAKE-WORD ACTIVE`), then test **double-clap** (two crisp claps ~0.25–0.5s apart) and **"Hey Vision"** wake phrase.
5. Verify clean exit closes all `python.exe` / `interface.py` processes and releases the microphone.
