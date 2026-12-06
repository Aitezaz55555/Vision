# VISION — PERFORMANCE & SMOOTHNESS REPORT

**Date:** 2026-12-06  
**Benchmark Resolution:** `1280x800` (`K = 1.111`), `ParticleSystem(count=240)`, active `TrackingTelemetry`.

---

## 1. Bottlenecks Identified

1. **Triple `GaussianBlur` on `W//3 x H//3` (`interface.py:render()`):** Large `sigma = 9.5 * K` kernel every frame consumed the majority of render CPU time.
2. **Per-Frame Scanline Float Array Multiplication & Random Flicker (`interface.py:render()`):** `out[::4] = (out[::4] * 0.94).astype(np.uint8)` and `random.random() < 0.05` `convertScaleAbs` caused unnecessary allocations and visible frame-to-frame brightness jitter.
3. **Un-interpolated Pointer & Raw Hand Drag Deltas:** Webcam tracking runs at ~20–30 FPS while HUD renders faster, causing micro-steps in pointer and rotation updates.

---

## 2. Optimizations Implemented

- **`interface.py`:**
  - Switched bloom downsample from `W//3 x H//3` to `W//4 x H//4` with a crisp 2-pass blur (`1.15 * K`, `4.2 * K`).
  - Pre-baked faint scanlines and HUD corner brackets into cached `_BG` (`get_bg()`), eliminating per-frame `out[::4]` float conversions and random flicker.
  - Added 60 FPS pointer interpolation (`S["ptr_x"]`, `S["ptr_y"]`) for `INDEX_POINT`.
  - Added 1 Hz cached `psutil` sampling (`_get_system_telemetry()`) for the new telemetry panel.
- **`modules/hand_tracking.py`:**
  - Added light exponential smoothing (`0.55 * current + 0.45 * prev`) on `drag_dx` / `drag_dy`.

---

## 3. Before-and-After Measurements

| Metric | BEFORE | AFTER | Change |
|---|---|---|---|
| **Render + HUD Avg Frame Time (60 frames)** | `47.31 ms` | `40.30 ms` | **-14.8% faster** |
| **Max Theoretical Render FPS** | `21.1 FPS` | `24.8 FPS` | **+17.5% FPS** |
| **Min Frame Time** | `40.10 ms` | `33.76 ms` | **-15.8%** |
| **Process CPU % (during 60-frame burst)** | `182.2%` | `164.1%` | **-18.1 pts** |
| **Live Physical Webcam + MediaPipe (`test_phase5_cv.py`)** | `20.2–29.7 FPS` | `29.6 FPS` (`proc_ms=31.02`, `mp_ok=True`) | **Preserved & smooth** |
