"""
VISION Phase 5 Computer Vision, Hand Tracking & Holographic Interaction Tests
Combines real physical webcam hardware tests with deterministic 21-landmark
gesture/tracking/HUD-interaction tests.
"""

import os
import sys
import time
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import modules.hand_tracking as ht_mod
from modules.hand_tracking import HandTracker
from modules.particles import ParticleSystem
import interface


def make_hand_landmarks(
    wrist=(0.5, 0.7, 0.0),
    thumb_ext=True,
    index_ext=True,
    middle_ext=True,
    ring_ext=True,
    pinky_ext=True,
    pinch=False,
    scale=0.18,
):
    """Build a synthetic 21-landmark hand matching MediaPipe's normalized schema."""
    pts = [list(wrist) for _ in range(21)]
    wx, wy, wz = wrist

    # Knuckles / palm base
    pts[1] = [wx - 0.3 * scale, wy - 0.1 * scale, wz]
    pts[2] = [wx - 0.5 * scale, wy - 0.3 * scale, wz]
    pts[5] = [wx - 0.25 * scale, wy - 0.6 * scale, wz]
    pts[9] = [wx, wy - 0.65 * scale, wz]
    pts[13] = [wx + 0.25 * scale, wy - 0.6 * scale, wz]
    pts[17] = [wx + 0.45 * scale, wy - 0.5 * scale, wz]

    # Thumb (3=IP, 4=TIP)
    if pinch:
        pts[3] = [wx - 0.45 * scale, wy - 0.6 * scale, wz]
        pts[4] = [wx - 0.26 * scale, wy - 1.18 * scale, wz]
    elif thumb_ext:
        pts[3] = [wx - 0.65 * scale, wy - 0.45 * scale, wz]
        pts[4] = [wx - 0.85 * scale, wy - 0.65 * scale, wz]
    else:
        pts[3] = [wx + 0.10 * scale, wy - 0.45 * scale, wz]
        pts[4] = [wx + 0.20 * scale, wy - 0.48 * scale, wz]

    # Index (6=PIP, 8=TIP)
    pts[6] = [wx - 0.25 * scale, wy - 0.9 * scale, wz]
    if pinch or index_ext:
        pts[8] = [wx - 0.25 * scale, wy - 1.2 * scale, wz]
    else:
        pts[8] = [wx - 0.25 * scale, wy - 0.55 * scale, wz]

    # Middle (10=PIP, 12=TIP)
    pts[10] = [wx, wy - 0.95 * scale, wz]
    pts[12] = [wx, wy - 1.25 * scale, wz] if middle_ext else [wx, wy - 0.55 * scale, wz]

    # Ring (14=PIP, 16=TIP)
    pts[14] = [wx + 0.25 * scale, wy - 0.9 * scale, wz]
    pts[16] = [wx + 0.25 * scale, wy - 1.2 * scale, wz] if ring_ext else [wx + 0.25 * scale, wy - 0.55 * scale, wz]

    # Pinky (18=PIP, 20=TIP)
    pts[18] = [wx + 0.45 * scale, wy - 0.8 * scale, wz]
    pts[20] = [wx + 0.55 * scale, wy - 1.1 * scale, wz] if pinky_ext else [wx + 0.45 * scale, wy - 0.5 * scale, wz]

    return [SimpleNamespace(x=p[0], y=p[1], z=p[2]) for p in pts]


def make_results(hands_lms, labels=None):
    labels = labels or ["Right"] * len(hands_lms)
    handedness = [[SimpleNamespace(category_name=lbl)] for lbl in labels]
    return SimpleNamespace(hand_landmarks=hands_lms, handedness=handedness)


def run_phase5_tests():
    # =========================================================
    # A & E. REAL PHYSICAL WEBCAM & PERFORMANCE TESTS
    # =========================================================
    print("=== A & E. REAL WEBCAM HARDWARE & PERFORMANCE TESTS ===")
    ht = HandTracker()
    t0 = time.time()
    while ht.poll().preview_frame is None and (time.time() - t0) < 8.0:
        time.sleep(0.05)

    tel_live = ht.poll()
    assert tel_live.camera_ok is True, f"Live camera failed: {tel_live.status_label} {tel_live.error}"
    assert tel_live.preview_frame is not None and tel_live.preview_frame.shape[:2] == (480, 640)

    # Measure continuous streaming FPS over 1.2s
    time.sleep(1.2)
    tel_perf = ht.poll()
    print(f"LIVE WEBCAM PASSED -> shape={tel_perf.preview_frame.shape}, fps={tel_perf.fps:.1f}, proc_ms={tel_perf.process_ms:.2f}, mp_ok={tel_perf.mediapipe_ok}")
    if not tel_perf.mediapipe_ok:
        print(f"  [Truthful MediaPipe Diagnostic] {tel_perf.error}")

    # Stop & reinitialize
    ht.stop()
    assert ht.cap is None

    ht_re = HandTracker()
    t0 = time.time()
    while ht_re.poll().preview_frame is None and (time.time() - t0) < 8.0:
        time.sleep(0.05)
    assert ht_re.poll().camera_ok is True
    ht_re.stop()
    print("CAMERA STOP & REINITIALIZE PASSED")

    # Camera unavailable & disconnection tests
    orig_open = ht_mod.open_camera
    ht_mod.open_camera = lambda **kw: None
    try:
        ht_unavail = HandTracker()
        time.sleep(0.25)
        assert ht_unavail.poll().camera_ok is False and ht_unavail.poll().status_label == "CAMERA UNAVAILABLE"
        ht_unavail.stop()
    finally:
        ht_mod.open_camera = orig_open

    class DisconnectingCap:
        def read(self):
            return False, None
        def release(self):
            pass

    ht_mod.open_camera = lambda **kw: DisconnectingCap()
    try:
        ht_disc = HandTracker(config={"camera_target_fps": 60})
        t0 = time.time()
        while ht_disc.poll().status_label != "CAMERA DISCONNECTED" and (time.time() - t0) < 2.5:
            time.sleep(0.05)
        assert ht_disc.poll().status_label == "CAMERA DISCONNECTED" and ht_disc.poll().camera_ok is False
        ht_disc.stop()
    finally:
        ht_mod.open_camera = orig_open
    print("CAMERA UNAVAILABLE & DISCONNECTION TESTS PASSED")

    # =========================================================
    # B & C. HAND TRACKING & GESTURE RECOGNITION TESTS
    # =========================================================
    print("\n=== B & C. HAND TRACKING & GESTURE TESTS (21-landmark synthetic) ===")
    sim_ht = HandTracker(config={"gesture_stability_sec": 0.10, "gesture_debounce_sec": 0.40}, start_worker=False)
    frame_buf = np.zeros((480, 640, 3), dtype=np.uint8)

    def feed(lms, t_now, labels=None):
        sim_ht._process_detection(frame_buf.copy(), make_results(lms, labels), t_now)
        return sim_ht.poll()

    # 1. No hand visible
    t_empty = feed([], 1.0)
    assert t_empty.hands_count == 0 and t_empty.active_gesture == "NONE"

    # 2. Accidental partial 1-frame flicker should NOT change stable gesture immediately
    palm_lms = make_hand_landmarks(thumb_ext=True, index_ext=True, middle_ext=True, ring_ext=True, pinky_ext=True)
    t_flicker = feed([palm_lms], 1.10)
    assert t_flicker.gesture_event is None, "1-frame flicker should not fire discrete event!"

    # 3. Stable OPEN_PALM (>= 0.10s)
    t_palm = feed([palm_lms], 1.25)
    assert t_palm.active_gesture == "OPEN_PALM" and t_palm.gesture_event == "PALM_BURST", t_palm
    # Held continuously -> should NOT fire PALM_BURST again
    t_palm_hold = feed([palm_lms], 1.45)
    assert t_palm_hold.gesture_event is None, "Held gesture re-fired!"

    # 4. CLOSED_FIST
    fist_lms = make_hand_landmarks(thumb_ext=False, index_ext=False, middle_ext=False, ring_ext=False, pinky_ext=False)
    feed([fist_lms], 1.70)
    feed([fist_lms], 1.85)
    t_fist = feed([fist_lms], 2.00)
    assert t_fist.active_gesture == "CLOSED_FIST" and t_fist.gesture_event == "FIST_LOCK", t_fist

    # 5. PINCH
    pinch_lms = make_hand_landmarks(pinch=True)
    feed([pinch_lms], 2.45)
    feed([pinch_lms], 2.60)
    t_pinch = feed([pinch_lms], 2.75)
    assert t_pinch.active_gesture == "PINCH" and t_pinch.gesture_event == "PINCH_SELECT", t_pinch

    # 6. INDEX_POINT + hand movement + proximity
    ptr1 = make_hand_landmarks(wrist=(0.3, 0.7, 0.0), thumb_ext=False, index_ext=True, middle_ext=False, ring_ext=False, pinky_ext=False, scale=0.15)
    ptr2 = make_hand_landmarks(wrist=(0.6, 0.6, 0.0), thumb_ext=False, index_ext=True, middle_ext=False, ring_ext=False, pinky_ext=False, scale=0.25)
    feed([ptr1], 2.90)
    feed([ptr2], 3.05)
    t_ptr = feed([ptr2], 3.20)
    assert t_ptr.active_gesture == "INDEX_POINT" and t_ptr.pointer_point is not None
    assert t_ptr.drag_dx >= 0.0 and t_ptr.hand_depth > 0.05

    # 7. TWO_FINGERS + Dual hands (Left + Right)
    two_lms = make_hand_landmarks(thumb_ext=False, index_ext=True, middle_ext=True, ring_ext=False, pinky_ext=False)
    feed([two_lms], 3.40, labels=["Left"])
    feed([two_lms], 3.55, labels=["Left"])
    feed([two_lms], 3.70, labels=["Left"])
    t_two = feed([two_lms], 3.85, labels=["Left"])
    assert t_two.active_gesture == "TWO_FINGERS" and t_two.hands[0].handedness == "Left", f"Got {t_two.active_gesture}"

    t_dual = feed([palm_lms, palm_lms], 3.90, labels=["Left", "Right"])
    assert t_dual.hands_count == 2
    feed([palm_lms, palm_lms], 4.05, labels=["Left", "Right"])
    t_dual2 = feed([palm_lms, palm_lms], 4.20, labels=["Left", "Right"])
    assert t_dual2.active_gesture == "DUAL_OPEN_PALMS"

    # 8. Temporary tracking loss & recovery
    t_lost = feed([], 4.35)
    assert t_lost.hands_count == 0
    t_rec = feed([palm_lms], 4.50)
    assert t_rec.hands_count == 1
    print("HAND TRACKING & ALL 5 GESTURES + STABILITY/DEBOUNCE PASSED")

    # =========================================================
    # D. HOLOGRAPHIC INTERACTION TESTS
    # =========================================================
    print("\n=== D. HOLOGRAPHIC INTERACTION TESTS ===")
    ps = ParticleSystem(count=60)
    state = dict(interface.S)
    state["offset_x"] = 0.0
    state["offset_y"] = 0.0
    state["vyaw"] = 1.0

    # Hand movement & open palm burst
    interface.apply_hand_telemetry_to_hud(t_palm, state, 1280, 800, 0.03, 10.0, particle_system=ps, last_burst_time=0.0)
    assert state["gesture_label"] == "OPEN_PALM"
    assert state["target_offset_x"] != 0.0 or state["target_offset_y"] != 0.0

    # Pinch ripple
    interface.apply_hand_telemetry_to_hud(t_pinch, state, 1280, 800, 0.03, 10.5, particle_system=ps, last_burst_time=10.0)
    assert len(ps.ripples) >= 1

    # Closed fist damping
    vyaw_before = state["vyaw"]
    interface.apply_hand_telemetry_to_hud(t_fist, state, 1280, 800, 0.05, 11.0, particle_system=ps, last_burst_time=10.0)
    assert abs(state["vyaw"]) < abs(vyaw_before)

    # Render frame with INDEX_POINT pointer reticle & PIP
    img = interface.render(state["yaw"], state["pitch"], state["zoom"], 1.0, particle_system=ps, telemetry=t_ptr)
    interface.draw_camera_pip(img, frame_buf, interface.K, telemetry=t_ptr)
    assert img.shape == (interface.H, interface.W, 3)

    # Hand disappears -> returns to idle
    interface.apply_hand_telemetry_to_hud(t_empty, state, 1280, 800, 0.05, 12.0, particle_system=ps, last_burst_time=10.0)
    assert state["gesture_label"] == "" and state["target_offset_x"] == 0.0 and state["target_offset_y"] == 0.0
    print("HOLOGRAPHIC INTERACTION & RENDERING TESTS PASSED")

    print("\n[SUCCESS] All Phase 5 tests PASSED!")


if __name__ == "__main__":
    run_phase5_tests()
