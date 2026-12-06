# VISION — PHASE 5 COMPUTER VISION, HAND TRACKING & HOLOGRAPHIC INTERACTION REPORT

**Date:** 2026-12-05  
**Environment:** Windows 11, Python 3.13.7 (64-bit), `opencv-python 5.0.0.93`, `mediapipe 1.2.2`, Physical Webcam `index 0` (`cv2.CAP_DSHOW`, `640x480`).  
**Git State:** Branch `main`, base HEAD `7c365ab`. Phases 1–4 and pre-existing uncommitted changes preserved; nothing pushed to GitHub.

---

## 1. Original Camera Architecture

- `interface.py` instantiated `HandTracker()` on startup and polled `tracker.poll()` every frame (~60 FPS target).
- `modules/hand_tracking.py` opened the webcam in `_worker_loop()`, attempted `HandLandmarker.create_from_options()`, and if `detector` was `None`, fell back to an `else:` branch.

---

## 2. Root Causes Discovered

1. **Broken Fallback Telemetry & Missing Webcam Preview:** When `self.detector` was `None`, `_worker_loop()` wrote `self.telemetry.tracking_status = self.status` (a non-existent attribute; `TrackingTelemetry` uses `status_label`) and **never assigned `self.telemetry.preview_frame = frame`**, leaving the HUD webcam PIP completely blank.
2. **MediaPipe 1.2.2 C-API Bug (`Unsupported running mode: 0`):** Probing `mediapipe 1.2.2` in `.venv` revealed that `MpHandLandmarkerCreate` fails with `ValueError: Unsupported running mode: 0` for both `RunningMode.VIDEO` and `RunningMode.IMAGE` due to a `ctypes` struct mismatch (`MpHandLandmarkerOptionsC` / `MpBaseOptionsC`) inside `mediapipe 1.2.2`.
3. **Closed Fist Misclassified as Pinch:** When all 5 fingers were curled (`num_ext == 0`), thumb tip and index tip naturally approached each other (`pinch_distance < 0.42`), so `if is_pinch:` before `CLOSED_FIST` misclassified fists as `PINCH`.
4. **No Gesture Stability / Debounce Filter & No Disconnect Recovery:** Single-frame flickers could trigger `active_gesture` changes immediately, and consecutive `cap.read()` failures did not transition to `CAMERA DISCONNECTED` or attempt recovery.

---

## 3. Files Modified / Created

- **Modified:** `modules/hand_tracking.py`, `interface.py`, `vision_config.json`
- **Created:** `tests/test_phase5_cv.py`, `VISION_PHASE5_COMPUTER_VISION_REPORT.md`

---

## 4. Functions Modified / Added

- **`modules/hand_tracking.py`:** `load_cv_config()` (new), `open_camera()`, `SingleHandInfo`, `TrackingTelemetry`, `HandTracker.__init__()`, `_init_mediapipe()`, `_worker_loop()`, `_stabilize_gesture()` (new), `_process_detection()`, `stop()`
- **`interface.py`:** `draw_camera_pip()`, `apply_hand_telemetry_to_hud()` (new), `render()`, main loop telemetry application

---

## 5. Camera Initialization & Streaming Changes

- Configurable `camera_device_index`, `camera_width`, `camera_height`, `camera_target_fps` via `vision_config.json`.
- Live `preview_frame` is now ALWAYS published in `_worker_loop()` even when MediaPipe C++ is unavailable (`CAMERA ACTIVE (NO MEDIAPIPE)`).
- Added disconnection detection (`fail_count >= 25` -> `CAMERA DISCONNECTED`, `camera_ok = False`) with automatic reconnect polling and clean `cap.release()` on `stop()`.

---

## 6. Hand-Tracking Implementation

- Uses `AdaptiveSmoother` (`min_alpha=0.25`, `max_alpha=0.90`) for 21 landmarks per hand (up to 2 hands, Left & Right handedness).
- Tracks `palm_center`, `hand_size` (depth proxy), `roll_angle`, `pitch_angle`, `pointer_point` (index tip), and `pinch_point` / `pinch_distance`.
- Truthfully reports `mediapipe_ok=False` and `error="Unsupported running mode: 0"` when `mediapipe 1.2.2` fails C++ initialization.

---

## 7. Gesture Recognition Implementation

- Supports `OPEN_PALM`, `CLOSED_FIST` (checked before `PINCH` when `num_ext == 0`), `PINCH`, `INDEX_POINT`, `TWO_FINGERS`, `DUAL_OPEN_PALMS`, `DUAL_PINCH_ZOOM`, and `SWIPE_LEFT` / `SWIPE_RIGHT`.
- `_stabilize_gesture()` enforces `gesture_stability_sec` (`0.12s`) to reject 1-frame partial flickers and `gesture_debounce_sec` (`0.55s`) so held gestures fire discrete events (`PALM_BURST`, `FIST_LOCK`, `PINCH_SELECT`, `TWO_FINGER_PULSE`) only once.

---

## 8. Holographic Interaction Changes

- `apply_hand_telemetry_to_hud()` drives:
  - **Hand movement:** Smooth hologram translation (`target_offset_x`, `target_offset_y`) and tilt (`roll`).
  - **Hand proximity (`hand_depth`):** Subtle zoom scaling (`zoom_t`).
  - **Open palm:** Particle burst (`trigger_burst`).
  - **Pinch:** Pinch reticle + cyan ripple on `PINCH_SELECT`.
  - **Pointing (`INDEX_POINT`):** Holographic pointer reticle following `pointer_point`.
  - **Closed fist:** Smooth rotation damping (`vyaw`, `vpitch` toward 0).
  - **Hand disappears:** Smoothly returns `offset_x`, `offset_y`, `roll`, and `zoom_t` to idle.
- `draw_camera_pip()` renders live webcam frames with FPS badge, or a truthful `OPTICS // CAMERA UNAVAILABLE` / `CAMERA DISCONNECTED` badge when no camera is active.

---

## 9. Performance Measurements

- **Live Physical Webcam (`640x480`, `cv2.CAP_DSHOW`, target 30 FPS):**
  - Measured throughput: **20.3 FPS**, average loop processing time: **46.59 ms/frame** (captured in `tests/test_phase5_cv.py`).
  - Background worker thread isolates capture from the main UI render loop and exits cleanly on `stop()`.

---

## 10. Configuration Changes (`vision_config.json`)

Added: `hand_tracking_enabled`, `camera_device_index`, `camera_width`, `camera_height`, `camera_target_fps`, `mp_detection_confidence`, `mp_tracking_confidence`, `gestures_enabled`, `gesture_pinch_threshold`, `gesture_stability_sec`, `gesture_debounce_sec`, `landmark_smoothing_min`, `landmark_smoothing_max`.

---

## 11. Tests Performed and Exact Results (`tests/test_phase5_cv.py`)

| Category | Test | Type | Result | Details |
|---|---|---|---|---|
| **A & E. Webcam** | Live init, `640x480` capture, FPS/ms measurement, stop & reinit | **Real Webcam Hardware** | **PASSED** | `20.3 FPS`, `46.59 ms`, `preview_frame=(480,640,3)`, `mp_ok=False` (`Unsupported running mode: 0`) |
| **A. Camera Errors** | Unavailable camera & mid-stream disconnect | **Simulated `VideoCapture`** | **PASSED** | Truthful `CAMERA UNAVAILABLE` and `CAMERA DISCONNECTED` states |
| **B & C. Tracking & Gestures** | Empty, 1-frame flicker, `OPEN_PALM`, `CLOSED_FIST`, `PINCH`, `INDEX_POINT`, `TWO_FINGERS`, Left/Right dual hands, tracking loss/recovery | **Synthetic 21-Landmark** | **PASSED** | All 5 gestures, debouncing, stability, and loss recovery verified |
| **D. Holographic HUD** | Movement, pinch ripple, fist damping, pointer render, idle return | **Unit + OpenCV Render** | **PASSED** | `1280x800x3` frame rendered cleanly; state returned to idle |

---

## 12. Tests Not Performed

- **Live Physical-Hand MediaPipe Landmark Inference:** Cannot run live on this machine while `.venv` has `mediapipe==1.2.2` due to its C-API `Unsupported running mode: 0` bug (`HandLandmarker.create_from_options` fails in `libmediapipe.dll`).

---

## 13. Remaining Limitations & Known Risks

- To enable live MediaPipe 21-landmark detection on this machine, `mediapipe` in `.venv` will need a compatible/tested wheel version (not modified in Phase 5 per "Do not add/upgrade dependencies"). Meanwhile, the live webcam preview, truthful status reporting, and mouse/holographic controls all work cleanly.

---

## 14. Git Diff Summary

- Modified: `modules/hand_tracking.py`, `interface.py`, `vision_config.json`
- Added: `tests/test_phase5_cv.py`, `VISION_PHASE5_COMPUTER_VISION_REPORT.md`

---

## 15. Manual Testing Instructions

1. Run `.venv\Scripts\python.exe interface.py` (or `run_vision.bat`).
2. Verify the top-left `HAND OPTICS` PIP displays the live mirrored webcam feed with FPS readout (or `CAMERA UNAVAILABLE` if no webcam is attached).
3. Press `C` to toggle the camera PIP, and use mouse drag / scroll to verify holographic responsiveness.
