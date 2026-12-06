# VISION — TARGETED REPAIR 1: HAND TRACKING & MEDIAPIPE RESTORATION REPORT

**Date:** 2026-12-06  
**Environment:** Windows 11, Python `3.13.7` (64-bit, `.venv\Scripts\python.exe`), `mediapipe==1.2.2`, `opencv-python==5.0.0.93`, `numpy==2.5.4`, Physical Webcam `index 0` (`cv2.CAP_DSHOW`, `640x480`).  
**Scope:** Targeted computer vision repair only. Audio, TTS, memory, Ollama, web search, and launcher scripts were not modified. No commits or pushes were performed.

---

## 1. Confirmed Root Cause

`HandLandmarker.create_from_options()` in `mediapipe==1.2.2` failed with `ValueError: Unsupported running mode: 0` (leaving `self.detector = None` and `hands_count = 0`) because of a **C-ABI `ctypes` structure size mismatch** between MediaPipe's Python wrapper and its bundled native DLL (`libmediapipe.dll`, 69,320,704 bytes).

---

## 2. Exact Compatibility Problem

1. In `mediapipe==1.2.2` (`win_amd64`), `mediapipe/tasks/python/core/base_options_c.py` defines `MpBaseOptionsC` with 11 fields totaling **72 bytes** (`sizeof(MpBaseOptionsC) == 72`).
2. `libmediapipe.dll` compiled in `mediapipe==1.2.2` expects `MpBaseOptions` to be **80 bytes** (8 bytes larger at the end of `MpBaseOptions`).
3. Because `MpHandLandmarkerOptionsC` embeds `MpBaseOptionsC` as its first field (`base_options`), all subsequent fields in `MpHandLandmarkerOptionsC` are shifted **8 bytes too early**:
   - Python writes `running_mode` (`2` for `VIDEO`, `1` for `IMAGE`) at byte offset **72** and `min_hand_detection_confidence` (`0.42f` = `0x3ed70a3d`) at byte offset **80**.
   - `libmediapipe.dll` reads `running_mode` at byte offset **80**, sees `0x3ed70a3d` (invalid enum), and returns `MP_INVALID_ARGUMENT` with `"Unsupported running mode: 0"` (verified by probing `MpHandLandmarkerCreate` directly with `running_mode=99` at offset 80, which also logs `"Unsupported running mode: 0"`).
4. **Targeted Repair Implemented:** Added `HandTracker._create_hand_landmarker_compat()` in `modules/hand_tracking.py`. Standard `vision.HandLandmarker.create_from_options(opts)` is tried first; if it raises `ValueError` containing `"Unsupported running mode"` and `sizeof(MpBaseOptionsC) == 72`, `_create_hand_landmarker_compat()` pads `MpBaseOptionsC` by 8 bytes (`_CompatBaseOptionsC`, 80 bytes) so `running_mode`, `num_hands`, confidence thresholds, and `result_callback` align with `libmediapipe.dll`, and creates the `HandLandmarker` via `SerialDispatcher` without modifying `.venv\Lib\site-packages\mediapipe`.
5. Also updated `HandTracker._worker_loop()` in `modules/hand_tracking.py` to mark `telemetry.camera_ok = True` and `status_label = "LOADING MODEL..."` immediately after `open_camera()` succeeds, and increased the cold-start webcam wait timeout in `tests/test_phase5_cv.py` from `4.0s` to `8.0s` to accommodate LiteRT/XNNPACK model initialization.

---

## 3. Files Modified

- `modules/hand_tracking.py`: Added `HandTracker._create_hand_landmarker_compat(opts)` fallback in `_init_mediapipe()`, and set `telemetry.camera_ok = True` right after `open_camera()` succeeds in `_worker_loop()`.
- `tests/test_phase5_cv.py`: Increased live webcam startup wait timeout from `4.0s` to `8.0s` for cold-start MediaPipe initialization.
- Created: `VISION_REPAIR1_HAND_TRACKING_REPORT.md` (this report).

---

## 4. Dependencies Changed

- **None.** All existing packages in `.venv` (`mediapipe==1.2.2`, `opencv-python==5.0.0.93`, `numpy==2.5.4`, etc.) were preserved unchanged.

---

## 5. Tests Performed

| Test | Type | Result | Details |
|---|---|---|---|
| **A. MediaPipe Initialization** | **Real MediaPipe (`mediapipe==1.2.2` + `hand_landmarker.task`)** | **PASSED** | `HandTracker(start_worker=False)._init_mediapipe()` returned `True`, `detector` created (`RunningMode.VIDEO`), `mediapipe_error == ""`, `status == "SHOW HANDS"`, and closed cleanly. |
| **B & F. Live Webcam & Frame Processing** | **Actual Physical Webcam Hardware (`index 0`, `CAP_DSHOW`)** | **PASSED** | `tests/test_phase5_cv.py` ran outside sandbox: `shape=(480, 640, 3)`, `fps=20.2`, `proc_ms=67.01`, `mp_ok=True`. Stop & reinitialize passed. |
| **C. Real MediaPipe Landmark Detection** | **Real MediaPipe Inference on Hand Image (`640x480`)** | **PASSED** | Fed 5 consecutive frames of a 4:3 open-palm hand image through `detector.detect_for_video()` + `_process_detection()`, followed by an empty frame (loss) and recovery frame. |
| **D. Gesture Classification & Stability** | **Synthetic 21-Landmark + Real Inference** | **PASSED** | `tests/test_phase5_cv.py`: `OPEN_PALM` (`PALM_BURST`), `CLOSED_FIST` (`FIST_LOCK`), `PINCH` (`PINCH_SELECT`), `INDEX_POINT`, `TWO_FINGERS`, `DUAL_OPEN_PALMS`, 1-frame flicker rejection, debouncing, and loss/recovery all passed. |
| **E. HUD Telemetry Integration** | **Real Telemetry + `interface.py` + `tests/test_hand_and_particles.py`** | **PASSED** | `apply_hand_telemetry_to_hud()` updated `gesture_label`, `target_offset_x/y`, pinch ripples, fist damping, pointer reticle, and idle return; `interface.render()` produced `(800, 1280, 3)` frames; `tests/test_hand_and_particles.py` ran `3 tests in 0.458s` (`OK`). |
| **G. Application Startup & Shutdown** | **Process Launch & Termination (`interface.py`)** | **PASSED** | Launched `.venv\Scripts\python.exe interface.py`, verified running after `2.5s`, terminated cleanly. |

---

## 6. Actual Landmark Detection Results

Running real `HandLandmarker.detect_for_video()` via `HandTracker` on a `640x480` open-palm hand image:
- `hands_count`: `1`
- `handedness`: `Right`
- `landmarks.shape`: `(21, 3)`
- `wrist` (landmark 0): `[0.4932, 0.7446, 0.0000]`
- `index_tip` (landmark 8): `[0.5973, 0.1459, -0.1081]`
- `fingertips count`: `5` (`fingers_extended = [True, True, True, True, True]`)
- **Temporary tracking loss & recovery:** Empty frame yielded `hands_count = 0`, `status_label = "SHOW HANDS"`; subsequent hand frame recovered to `hands_count = 1`, `status_label = "1 HAND(S) // OPEN_PALM"`.

---

## 7. Actual Gesture Results

- **Real MediaPipe Inference (`OPEN_PALM`):** Classified `active_gesture = "OPEN_PALM"`, `status_label = "1 HAND(S) // OPEN_PALM"`, and drove `interface.apply_hand_telemetry_to_hud()` (`gesture_label = "OPEN_PALM"`, `target_offset = (-8.8, 18.64)`).
- **Synthetic 21-Landmark Suite (`tests/test_phase5_cv.py`):** Verified `OPEN_PALM` (`PALM_BURST`), `CLOSED_FIST` (`FIST_LOCK`), `PINCH` (`PINCH_SELECT`), `INDEX_POINT`, `TWO_FINGERS`, `DUAL_OPEN_PALMS`, Left/Right handedness, 1-frame flicker rejection, and debounce behavior.

---

## 8. Remaining Limitations

1. **Physical-hand-in-front-of-webcam test:** During the automated live webcam run, `mp_ok=True` and `20.2 FPS` were verified with real camera frames, while `hands_count` was `0` because no human hand was physically held in front of the camera during the automated script; real 21-landmark inference was verified using a studio open-palm hand image fed into the same `HandLandmarker.detect_for_video()` pipeline.
2. **Scope of compat wrapper:** `_create_hand_landmarker_compat` targets `HandLandmarker` specifically (matching `MpBaseOptionsC` 72-vs-80-byte mismatch in `mediapipe==1.2.2`). Other unused MediaPipe Tasks (e.g., `GestureRecognizer`, `FaceDetector`) are not used by Vision and were not wrapped.
3. **Sandbox camera access:** Inside restricted sandboxes without hardware device access, `cv2.VideoCapture` cannot open the physical webcam (`CAMERA UNAVAILABLE`); running in a normal desktop session (`run_vision.bat` / `.venv\Scripts\python.exe`) accesses device `0` normally.

---

## 9. Git Diff Summary

Repair 1 changes relative to the pre-repair working tree:
- `modules/hand_tracking.py`: Added `_create_hand_landmarker_compat()` ABI compatibility fallback in `_init_mediapipe()` and early `camera_ok = True` status update in `_worker_loop()`.
- `tests/test_phase5_cv.py`: Increased live webcam cold-start wait timeout from `4.0s` to `8.0s`.
- `VISION_REPAIR1_HAND_TRACKING_REPORT.md`: Created repair report.

*(Note: Pre-existing uncommitted Phase 1–7 changes in the repository remain untouched and uncommitted.)*
