# VISION — TARGETED REPAIR 2: MICROPHONE, WAKE-WORD & SPEECH RECOGNITION REPORT

**Date:** 2026-12-06  
**Environment:** Windows 11, Python `3.13.7` (64-bit, `.venv\Scripts\python.exe`), `PyAudio 0.2.14`, `SpeechRecognition 3.17.0`, Physical Mic `[1] Microphone (Realtek(R) Audio)`.  
**Scope:** Targeted audio input, calibration, wake-word, and STT repair only. Webcam/hand tracking, HUD design, memory, text-chat, web research, launchers, and TTS were not modified. No commits or pushes were performed.

---

## 1. Confirmed Root Causes

1. **Calibration Disconnect (`vision.py` vs `modules/audio_manager.py`):** `vision.calibrate_microphone_once()` calibrated `vision.recognizer` (`vision.py:390`) using legacy `vision.get_microphone()`, never calibrating `audio_manager.recognizer` (`modules/audio_manager.py:63`). As a result, `audio_manager.recognizer` retained `energy_threshold = 55` from `vision_config.json`, causing room/fan noise to trigger false recordings.
2. **Standby Stream Pause Race (`modules/audio_manager.py`):** `AudioInputManager.pause_standby()` called `_close_standby_stream()` without acquiring `self.audio_lock`, racing with `_standby_loop()` while it was inside `self._stream.read()`.
3. **Low Wake-Word Energy Gate & Shadowed `is_wake_phrase`:** `_standby_loop()` used `speech_thresh = max(45.0, ambient_rms * 2.2)` with no dispatch cooldown, and `vision.py:2435` redefined a legacy substring `is_wake_phrase()` that shadowed the word-boundary `is_wake_phrase` imported from `modules/audio_manager.py`.
4. **Stale Microphone Device Cache (`modules/stt.py`):** `get_default_device_index()` returned `_cached_mic_index` without verifying the device was still present/input-capable, risking stale failures on Bluetooth/USB microphone disconnects.
5. **Non-Functional SAPI Fallback & Coarse Failure Reasons (`modules/stt.py`):** `transcribe_sapi_fallback()` returned `""` unconditionally, and `transcribe_audio_detailed()` did not distinguish `no_speech`, `unintelligible`, `network_unavailable`, `mic_unavailable`, and `engine_unavailable` via explicit `reason` codes.

---

## 2. Files Modified

- `modules/stt.py`
- `modules/audio_manager.py`
- `vision.py`
- Created: `VISION_REPAIR2_AUDIO_INPUT_REPORT.md` (this report)

---

## 3. Exact Changes Made

### `modules/stt.py`
- Added `invalidate_device_cache()` and `list_input_devices()` (filtering strictly on `maxInputChannels > 0`).
- Updated `get_default_device_index()` to validate `_cached_mic_index` against PyAudio device info before reusing it, and fall back to scanning available input devices if the default device query fails.
- Updated `PersistentMicrophone.__enter__()` to invalidate the device cache and try the default input device plus all available input devices before raising `primary_err`.
- Implemented COM-initialized `DispatchWithEvents("SAPI.SpInProcRecoContext", ...)` event handling in `transcribe_sapi_fallback()` to extract `Result.PhraseInfo.GetText()` when a Windows SAPI5 recognizer is installed (returning `""` cleanly when unavailable).
- Updated `transcribe_audio_detailed()` to detect ultra-short/empty audio (`< 320` bytes) and return structured `reason` values (`ok`, `no_speech`, `unintelligible`, `network_unavailable`, `engine_unavailable`) while preserving existing `status` values.

### `modules/audio_manager.py`
- Added `AudioInputManager._apply_calibration_floor()`, `AudioInputManager.calibrate(duration=0.8, force=False)`, and `AudioInputManager.reset_recognizer()`.
- Updated `AudioInputManager.resolve_device()` to validate devices (`maxInputChannels > 0`), invalidate stale cache on failure, and fall back via `list_input_devices()`.
- Updated `AudioInputManager.pause_standby()` to acquire `self.audio_lock` before calling `self._close_standby_stream()`.
- Updated `_standby_loop()` to raise the wake-word energy gate to `max(95.0, self.clap_detector.ambient_rms * 2.8)`, add a `0.4s` dispatch cooldown, and call `invalidate_device_cache()` on stream read errors.
- Updated `capture_and_transcribe()` to perform ambient calibration automatically if `self._last_calibration_time == 0.0`, invalidate device cache on mic errors, and return `reason="no_speech"` / `reason="mic_unavailable"`.

### `vision.py`
- Updated `calibrate_microphone_once(force=False)` to delegate to `audio_manager.calibrate(duration=0.8, force=force)` and sync `vision.recognizer.energy_threshold`.
- Updated `reset_audio_pipeline()` to also call `audio_manager.reset_recognizer()`.
- Removed the shadowed legacy `def is_wake_phrase(text)` definition so `modules.audio_manager.is_wake_phrase` is used consistently.

---

## 4. Dependencies Changed

- **None.** No packages were installed, upgraded, or removed in `.venv`.

---

## 5. Tests Performed & Results

| Test | Type | Result | Details |
|---|---|---|---|
| **A. Static & Syntax Checks** | `py_compile` + module assertions | **PASSED** | `modules/stt.py`, `modules/audio_manager.py`, `modules/clap.py`, `vision.py` compiled cleanly; `vision.is_wake_phrase is modules.audio_manager.is_wake_phrase`. |
| **B. Phase 3 Audio Suite** | `tests/test_phase3_audio_input.py` | **PASSED** | Real mic capture (`[1] Microphone (Realtek(R) Audio)`), standby pause/resume/shutdown/reinit, simulated clap tests, wake-word tests, STT failure modes, and voice-to-queue integration all passed. |
| **B. Device Enumeration & Fallback** | Real PyAudio + invalid index `9999` | **PASSED** | `list_input_devices()` returned 5 input-only devices (`[0, 1, 4, 5, 9]`); invalid index `9999` fell back to `[1] Microphone (Realtek(R) Audio)`. |
| **B. Calibration & Recognizer Reset** | Real mic ambient calibration | **PASSED** | `vision.calibrate_microphone_once(force=True)` calibrated `audio_manager.recognizer.energy_threshold` from `55` to `150`; `reset_audio_pipeline()` reset `_last_calibration_time = 0.0`. |
| **B. STT Failure Mode Distinction** | Simulated `sr.Recognizer` | **PASSED** | Verified `no_speech`, `unintelligible`, `network_unavailable`, and `engine_unavailable` `reason` values. |
| **C. Standby -> Active -> Resume Lifecycle** | Real physical microphone | **PASSED** | Standby stream opened, 1.0s room ambient produced 0 wake/clap false triggers, `capture_and_transcribe(timeout=1)` closed standby stream cleanly and returned timeout/`no_speech`, `resume_standby()` reopened stream, `shutdown()` released PyAudio. |

---

## 6. Actual Hardware Test Results

- **Physical Microphone Verified:** `[1] Microphone (Realtek(R) Audio)` (2 input channels, 44100 Hz default).
- **Ambient Calibration:** Measured live room noise and calibrated `audio_manager.recognizer.energy_threshold = 150`.
- **Standby Stability:** Standby 16 kHz stream ran continuously for 1.0s on live room audio with 0 false wake-word triggers and 0 false double-clap triggers.
- **Exclusive Handoff:** `capture_and_transcribe(timeout=1)` cleanly paused and closed the standby stream, listened for 1s of silence without error, and `resume_standby()` reopened the standby stream cleanly.
- **Not Tested Live:** Live spoken human voice phrases (`"Hey Vision"` and spoken commands) through online Google Speech Recognition and live physical double-clap by hand were not performed in this automated session.

---

## 7. Remaining Limitations

- **Offline STT:** `faster-whisper` is not installed in `.venv`, and Windows SAPI5 `SpInprocRecognizer` has no speech recognition profile/driver active on this machine (`0x80045077`). Consequently, live speech-to-text requires internet access for `google_cascade` (`en-IN` -> `en-US` -> `en-GB`).

---

## 8. Known Issues Requiring Repair 3 (TTS)

- **TTS Barge-In Factory Mismatch (`vision.py:614-615`):** `StreamingTTSManager` is still initialized with `microphone_factory=get_microphone` and `recognizer_factory=create_recognizer` (legacy `vision.py` helpers) instead of `audio_manager.get_microphone` / `audio_manager.recognizer` (intentionally untouched in Repair 2 per scope restrictions).
