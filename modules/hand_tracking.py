"""
VISION AI - Advanced Hand Tracking & Gesture Recognition Engine
Provides real-time multi-hand tracking, 21-landmark 3D extraction,
adaptive low-pass jitter smoothing, velocity/proximity tracking,
debounced/stabilized gesture classification (Open Palm, Closed Fist,
Pinch, Index Point, Two-Fingers, Swipe), and live webcam streaming.
"""

import json
import math
import os
import subprocess
import sys
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from typing import List, Tuple, Dict, Optional, Any

import cv2
import numpy as np


def _suppress_bad_image_dialogs():
    """Suppresses OS-level Bad Image and hard error modal dialogs so Python handles them cleanly."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes
            flags = 0x0001 | 0x0002 | 0x8000
            ctypes.windll.kernel32.SetErrorMode(flags)
            try:
                ctypes.windll.kernel32.SetThreadErrorMode.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
                ctypes.windll.kernel32.SetThreadErrorMode.restype = wintypes.BOOL
                old_m = wintypes.DWORD()
                ctypes.windll.kernel32.SetThreadErrorMode(flags, ctypes.byref(old_m))
            except Exception:
                pass
            try:
                fn = ctypes.windll.ntdll.NtSetInformationProcess
                fn.argtypes = [wintypes.HANDLE, wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG]
                fn.restype = wintypes.LONG
                h = ctypes.windll.kernel32.GetCurrentProcess()
                m = wintypes.ULONG(flags)
                fn(h, 12, ctypes.byref(m), ctypes.sizeof(m))
            except Exception:
                pass
        except Exception:
            pass


_suppress_bad_image_dialogs()

mp = None
HAS_MP = None


def _get_mp():
    global mp, HAS_MP
    if mp is None and HAS_MP is not False:
        _suppress_bad_image_dialogs()
        try:
            import mediapipe as _mp
            mp = _mp
            HAS_MP = True
        except (Exception, OSError):
            HAS_MP = False
    return mp


MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/hand_landmarker/"
             "hand_landmarker/float16/1/hand_landmarker.task")

SCRIPT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL_PATH = os.path.join(SCRIPT_DIR, "hand_landmarker.task")
CONFIG_PATH = os.path.join(SCRIPT_DIR, "vision_config.json")

HAND_CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 4),        # Thumb
    (0, 5), (5, 6), (6, 7), (7, 8),        # Index
    (0, 9), (9, 10), (10, 11), (11, 12),   # Middle
    (0, 13), (13, 14), (14, 15), (15, 16), # Ring
    (0, 17), (17, 18), (18, 19), (19, 20), # Pinky
    (5, 9), (9, 13), (13, 17)              # Palm Knuckle Arc
]


def load_cv_config() -> Dict[str, Any]:
    defaults: Dict[str, Any] = {
        "hand_tracking_enabled": True,
        "camera_device_index": None,
        "camera_width": 640,
        "camera_height": 480,
        "camera_target_fps": 30,
        "mp_detection_confidence": 0.42,
        "mp_tracking_confidence": 0.45,
        "gestures_enabled": True,
        "gesture_pinch_threshold": 0.42,
        "gesture_stability_sec": 0.12,
        "gesture_debounce_sec": 0.55,
        "landmark_smoothing_min": 0.25,
        "landmark_smoothing_max": 0.90,
    }
    try:
        if os.path.isfile(CONFIG_PATH):
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                defaults.update({k: data[k] for k in defaults if k in data})
    except Exception:
        pass
    return defaults


def ensure_model_exists() -> str:
    """Ensures hand_landmarker.task is downloaded and valid."""
    if os.path.exists(MODEL_PATH) and os.path.getsize(MODEL_PATH) > 1_000_000:
        return MODEL_PATH

    print("[HandTracking] Downloading MediaPipe hand landmarker model (~7.8 MB)...")
    tmp = MODEL_PATH + ".part"
    curl_cmd = "curl.exe" if sys.platform.startswith("win") else "curl"
    try:
        subprocess.run([curl_cmd, "-L", "-f", "-s", "-o", tmp, MODEL_URL], check=True, timeout=120)
        if os.path.exists(tmp) and os.path.getsize(tmp) > 1_000_000:
            os.replace(tmp, MODEL_PATH)
            return MODEL_PATH
    except Exception as e:
        print(f"[HandTracking] Download error with curl: {e}, falling back to urllib...")
        try:
            urllib.request.urlretrieve(MODEL_URL, tmp)
            if os.path.exists(tmp) and os.path.getsize(tmp) > 1_000_000:
                os.replace(tmp, MODEL_PATH)
                return MODEL_PATH
        except Exception as e2:
            print(f"[HandTracking] Urllib failed: {e2}")

    return MODEL_PATH


def open_camera(device_index: Optional[int] = None, width: int = 640, height: int = 480):
    """Opens webcam using native Windows DSHOW or MSMF backend with configurable device index."""
    backends = [cv2.CAP_DSHOW, cv2.CAP_MSMF, cv2.CAP_ANY] if sys.platform.startswith("win") else [cv2.CAP_ANY]
    indices = [device_index] if isinstance(device_index, int) else [0, 1, 2, 3]
    for idx in indices:
        for be in backends:
            try:
                cap = cv2.VideoCapture(idx, be)
                if not cap.isOpened():
                    cap.release()
                    continue
                t_end = time.time() + 2.5
                while time.time() < t_end:
                    ok, frm = cap.read()
                    if ok and frm is not None and frm.size > 0:
                        print(f"[HandTracking] Webcam opened on device index {idx} ({be})")
                        cap.set(cv2.CAP_PROP_FRAME_WIDTH, int(width))
                        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, int(height))
                        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                        return cap
                    time.sleep(0.03)
                cap.release()
            except Exception:
                pass
    return None


class AdaptiveSmoother:
    """
    Adaptive low-pass exponential filter with velocity-sensitive smoothing.
    High smoothing (low alpha) when still to eliminate jitter;
    Snappy response (high alpha) during rapid hand movements.
    """
    def __init__(self, min_alpha: float = 0.25, max_alpha: float = 0.90, vel_scale: float = 8.0):
        self.min_alpha = min_alpha
        self.max_alpha = max_alpha
        self.vel_scale = vel_scale
        self.value: Optional[np.ndarray] = None
        self.prev_time: float = 0.0

    def filter(self, current: np.ndarray, timestamp: float) -> np.ndarray:
        if self.value is None:
            self.value = np.array(current, dtype=np.float32)
            self.prev_time = timestamp
            return self.value

        dt = max(1e-4, timestamp - self.prev_time)
        self.prev_time = timestamp

        velocity = np.linalg.norm(current - self.value) / dt
        norm_vel = min(1.0, velocity / self.vel_scale)
        alpha = self.min_alpha + (self.max_alpha - self.min_alpha) * (norm_vel ** 1.4)

        self.value = alpha * current + (1.0 - alpha) * self.value
        return self.value

    def reset(self):
        self.value = None


@dataclass
class SingleHandInfo:
    landmarks: np.ndarray           # (21, 3) normalized [0..1]
    smoothed_landmarks: np.ndarray  # (21, 3) filtered
    palm_center: Tuple[float, float, float]
    wrist: Tuple[float, float, float]
    hand_size: float
    roll_angle: float               # Radians
    pitch_angle: float              # Radians
    fingers_extended: List[bool]    # [Thumb, Index, Middle, Ring, Pinky]
    finger_spread: float
    is_pinch: bool
    pinch_distance: float
    pinch_point: Tuple[float, float, float]
    pointer_point: Tuple[float, float, float]
    gesture: str
    handedness: str                 # "Left" or "Right"


@dataclass
class TrackingTelemetry:
    hands_count: int = 0
    hands: List[SingleHandInfo] = field(default_factory=list)
    active_gesture: str = "NONE"
    gesture_event: Optional[str] = None
    drag_dx: float = 0.0
    drag_dy: float = 0.0
    zoom_factor: float = 1.0
    hand_roll: float = 0.0
    hand_depth: float = 1.0
    fingertip_points: List[Tuple[float, float, float]] = field(default_factory=list)
    palm_points: List[Tuple[float, float, float]] = field(default_factory=list)
    pointer_point: Optional[Tuple[float, float, float]] = None
    pinch_point: Optional[Tuple[float, float, float]] = None
    pinch_distance: float = 1.0
    status_label: str = "STANDBY"
    camera_ok: bool = False
    mediapipe_ok: bool = False
    error: str = ""
    fps: float = 0.0
    process_ms: float = 0.0
    confidence: float = 0.0
    preview_frame: Optional[np.ndarray] = None


class HandTracker:
    """
    Asynchronous Hand Tracker utilizing MediaPipe HandLandmarker (with graceful live-camera fallback).
    Operates capture and inference in a dedicated background worker to preserve 60 FPS UI rendering.
    """

    def __init__(self, config: Optional[Dict[str, Any]] = None, start_worker: bool = True):
        self.cfg = load_cv_config()
        if config:
            self.cfg.update(config)

        self.running = True
        self.lock = threading.Lock()
        self.cap = None
        self.detector = None
        self.worker = None
        self.status = "INITIALIZING..."
        self.mediapipe_error = ""
        self._start_time = time.time()
        self._last_timestamp_ms = 0

        min_a = float(self.cfg.get("landmark_smoothing_min", 0.25))
        max_a = float(self.cfg.get("landmark_smoothing_max", 0.90))
        self.smoothers = [AdaptiveSmoother(min_alpha=min_a, max_alpha=max_a) for _ in range(2)]
        self.prev_palm_pos = [None, None]
        self._smooth_dx = 0.0
        self._smooth_dy = 0.0
        self.prev_pinch_dist = None

        # Gesture stability & debounce state
        self.last_gesture = "NONE"
        self._candidate_gesture = "NONE"
        self._candidate_since = 0.0
        self._stable_gesture = "NONE"
        self.last_event_time = 0.0
        self._last_discrete_gesture = "NONE"
        self.swipe_history: List[Tuple[float, float]] = []

        # FPS measurement
        self._fps_frames = 0
        self._fps_t0 = time.time()
        self._current_fps = 0.0

        self.telemetry = TrackingTelemetry(status_label="INITIALIZING...")

        if start_worker and self.cfg.get("hand_tracking_enabled", True):
            self.status = "INITIALIZING SENSORS..."
            self.worker = threading.Thread(target=self._worker_loop, name="VisionHandTracker", daemon=True)
            self.worker.start()
        elif not self.cfg.get("hand_tracking_enabled", True):
            self.status = "HAND TRACKING DISABLED"
            self.telemetry.status_label = self.status

    @staticmethod
    def _create_hand_landmarker_compat(opts: Any) -> Any:
        """
        Workaround for mediapipe==1.2.2 win_amd64 ABI mismatch where Python's
        MpBaseOptionsC is 72 bytes while libmediapipe.dll expects 80 bytes.
        Pads MpBaseOptionsC by 8 bytes so HandLandmarkerOptions fields align.
        """
        import ctypes
        from mediapipe.tasks.python.core import async_result_dispatcher
        from mediapipe.tasks.python.core import base_options_c
        from mediapipe.tasks.python.core import mediapipe_c_bindings
        from mediapipe.tasks.python.vision import hand_landmarker as hl_mod
        from mediapipe.tasks.python.vision.core import image as image_lib

        if ctypes.sizeof(base_options_c.MpBaseOptionsC) != 72:
            raise ValueError("Unexpected MpBaseOptionsC size for compat path")

        class _CompatBaseOptionsC(ctypes.Structure):
            _fields_ = list(base_options_c.MpBaseOptionsC._fields_) + [
                ("_abi_pad", ctypes.c_void_p)
            ]

        class _CompatHandLandmarkerOptionsC(ctypes.Structure):
            _fields_ = [
                ("base_options", _CompatBaseOptionsC),
                ("running_mode", ctypes.c_int),
                ("num_hands", ctypes.c_int),
                ("min_hand_detection_confidence", ctypes.c_float),
                ("min_hand_presence_confidence", ctypes.c_float),
                ("min_tracking_confidence", ctypes.c_float),
                ("result_callback", hl_mod._C_TYPES_RESULT_CALLBACK),
            ]

        bo_c = opts.base_options.to_ctypes()
        compat_bo = _CompatBaseOptionsC()
        ctypes.memmove(ctypes.byref(compat_bo), ctypes.byref(bo_c), ctypes.sizeof(bo_c))

        lib = mediapipe_c_bindings.load_shared_library(hl_mod._CTYPES_SIGNATURES)

        def convert_result(c_result_ptr, image_ptr, timestamp_ms):
            c_result = c_result_ptr[0]
            py_result = hl_mod.HandLandmarkerResult.from_ctypes(c_result)
            py_image = image_lib.Image.create_from_ctypes(image_ptr)
            return (py_result, py_image, timestamp_ms)

        dispatcher = async_result_dispatcher.AsyncResultDispatcher(converter=convert_result)
        c_callback = dispatcher.wrap_callback(
            opts.result_callback, hl_mod._C_TYPES_RESULT_CALLBACK
        )
        compat_opts = _CompatHandLandmarkerOptionsC(
            base_options=compat_bo,
            running_mode=opts.running_mode.ctype,
            num_hands=opts.num_hands,
            min_hand_detection_confidence=opts.min_hand_detection_confidence,
            min_hand_presence_confidence=opts.min_hand_presence_confidence,
            min_tracking_confidence=opts.min_tracking_confidence,
            result_callback=c_callback,
        )

        handle = ctypes.c_void_p()
        opts_ptr = ctypes.cast(
            ctypes.byref(compat_opts),
            ctypes.POINTER(hl_mod.MpHandLandmarkerOptionsC),
        )
        lib.MpHandLandmarkerCreate(opts_ptr, ctypes.byref(handle))
        # Keep bo_c alive until MpHandLandmarkerCreate finishes reading string pointers
        _ = bo_c
        return hl_mod.HandLandmarker(
            lib=lib,
            handle=handle,
            dispatcher=dispatcher,
            async_callback=c_callback,
        )

    def _init_mediapipe(self) -> bool:
        _suppress_bad_image_dialogs()
        mp_module = _get_mp()
        if not mp_module or not HAS_MP:
            self.mediapipe_error = "mediapipe package unavailable"
            self.status = "CAMERA ACTIVE (NO MEDIAPIPE)"
            return False
        try:
            dll_p = os.path.join(os.path.dirname(mp_module.__file__), "tasks", "c", "libmediapipe.dll")
            if os.path.isfile(dll_p):
                try:
                    import ctypes
                    ctypes.CDLL(dll_p)
                except Exception as probe_err:
                    self.mediapipe_error = f"MediaPipe native DLL restricted: {probe_err}"
                    print(f"[HandTracking] {self.mediapipe_error}")
                    self.status = "CAMERA ACTIVE (NO MEDIAPIPE)"
                    return False

            from mediapipe.tasks import python as mp_python
            from mediapipe.tasks.python import vision
            model = ensure_model_exists()
            opts = vision.HandLandmarkerOptions(
                base_options=mp_python.BaseOptions(model_asset_path=model),
                running_mode=vision.RunningMode.VIDEO,
                num_hands=2,
                min_hand_detection_confidence=float(self.cfg.get("mp_detection_confidence", 0.42)),
                min_hand_presence_confidence=0.40,
                min_tracking_confidence=float(self.cfg.get("mp_tracking_confidence", 0.45)),
            )
            try:
                self.detector = vision.HandLandmarker.create_from_options(opts)
            except ValueError as ve:
                if "Unsupported running mode" in str(ve):
                    self.detector = self._create_hand_landmarker_compat(opts)
                else:
                    raise
            self._start_time = time.time()
            self._last_timestamp_ms = 0
            self.mediapipe_error = ""
            self.status = "SHOW HANDS"
            return True
        except (Exception, OSError) as e:
            self.mediapipe_error = str(e)
            self.status = "CAMERA ACTIVE (NO MEDIAPIPE)"
            print(f"[HandTracking] MediaPipe initialization note: {e}")
            return False

    def _worker_loop(self):
        _suppress_bad_image_dialogs()
        target_fps = max(5, min(60, int(self.cfg.get("camera_target_fps", 30))))
        frame_interval = 1.0 / target_fps
        dev_idx = self.cfg.get("camera_device_index")
        cam_w = int(self.cfg.get("camera_width", 640))
        cam_h = int(self.cfg.get("camera_height", 480))

        try:
            self.cap = open_camera(device_index=dev_idx, width=cam_w, height=cam_h)
            if self.cap is None:
                self.status = "CAMERA UNAVAILABLE"
                with self.lock:
                    self.telemetry.camera_ok = False
                    self.telemetry.status_label = "CAMERA UNAVAILABLE"
                    self.telemetry.error = "No working webcam detected."
                print("[HandTracking] Warning: Camera not detected. Mouse interaction active.")
                return

            self.status = "LOADING MODEL..."
            with self.lock:
                self.telemetry.camera_ok = True
                self.telemetry.status_label = self.status
            mp_ok = self._init_mediapipe()

            fail_count = 0
            while self.running:
                t_loop0 = time.time()
                if self.cap is None:
                    time.sleep(0.5)
                    self.cap = open_camera(device_index=dev_idx, width=cam_w, height=cam_h)
                    if self.cap is None:
                        continue
                    fail_count = 0

                ok, frame = self.cap.read()
                if not ok or frame is None or frame.size == 0:
                    fail_count += 1
                    if fail_count >= 25:
                        self.status = "CAMERA DISCONNECTED"
                        with self.lock:
                            self.telemetry.camera_ok = False
                            self.telemetry.status_label = "CAMERA DISCONNECTED"
                            self.telemetry.error = "Webcam disconnected during streaming."
                            self.telemetry.preview_frame = None
                        try:
                            self.cap.release()
                        except Exception:
                            pass
                        self.cap = None
                        fail_count = 0
                    time.sleep(0.02)
                    continue

                fail_count = 0
                frame = cv2.flip(frame, 1)
                t_now = time.time()
                ts_ms = max(self._last_timestamp_ms + 1, int((t_now - self._start_time) * 1000))
                self._last_timestamp_ms = ts_ms

                self._fps_frames += 1
                if t_now - self._fps_t0 >= 1.0:
                    self._current_fps = self._fps_frames / (t_now - self._fps_t0)
                    self._fps_frames = 0
                    self._fps_t0 = t_now

                if self.detector is not None and mp_ok:
                    try:
                        rgb = np.ascontiguousarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                        mp_lib = _get_mp()
                        if mp_lib:
                            mp_img = mp_lib.Image(image_format=mp_lib.ImageFormat.SRGB, data=rgb)
                            results = self.detector.detect_for_video(mp_img, ts_ms)
                            proc_ms = (time.time() - t_loop0) * 1000.0
                            self._process_detection(frame, results, t_now, proc_ms=proc_ms)
                    except Exception:
                        with self.lock:
                            self.telemetry.camera_ok = True
                            self.telemetry.preview_frame = frame
                else:
                    # Live webcam preview remains active even when MediaPipe C++ is unavailable
                    proc_ms = (time.time() - t_loop0) * 1000.0
                    with self.lock:
                        self.telemetry.camera_ok = True
                        self.telemetry.mediapipe_ok = False
                        self.telemetry.status_label = self.status
                        self.telemetry.error = self.mediapipe_error
                        self.telemetry.hands_count = 0
                        self.telemetry.fps = self._current_fps
                        self.telemetry.process_ms = proc_ms
                        self.telemetry.preview_frame = frame

                elapsed = time.time() - t_loop0
                if elapsed < frame_interval:
                    time.sleep(frame_interval - elapsed)
        except Exception as e:
            self.status = "CAMERA ERROR"
            with self.lock:
                self.telemetry.camera_ok = False
                self.telemetry.status_label = "CAMERA ERROR"
                self.telemetry.error = str(e)
            print(f"[HandTracking] Worker note: {e}")
        finally:
            if self.cap is not None:
                try:
                    self.cap.release()
                except Exception:
                    pass
                self.cap = None
            if self.detector is not None:
                try:
                    self.detector.close()
                except Exception as e:
                    print(f"[HandTracking] Detector cleanup error: {e}")
                self.detector = None

    def _stabilize_gesture(self, raw_gesture: str, t_now: float) -> Tuple[str, Optional[str]]:
        """Enforce minimum stability duration and debouncing for discrete gesture events."""
        if not self.cfg.get("gestures_enabled", True):
            return "NONE", None

        stability_sec = float(self.cfg.get("gesture_stability_sec", 0.12))
        debounce_sec = float(self.cfg.get("gesture_debounce_sec", 0.55))

        if raw_gesture != self._candidate_gesture:
            self._candidate_gesture = raw_gesture
            self._candidate_since = t_now

        if (t_now - self._candidate_since) >= stability_sec:
            self._stable_gesture = raw_gesture

        discrete_event = None
        if (
            self._stable_gesture in ("PINCH", "OPEN_PALM", "CLOSED_FIST", "TWO_FINGERS")
            and self._stable_gesture != self._last_discrete_gesture
            and (t_now - self.last_event_time) >= debounce_sec
        ):
            self._last_discrete_gesture = self._stable_gesture
            self.last_event_time = t_now
            event_map = {
                "PINCH": "PINCH_SELECT",
                "OPEN_PALM": "PALM_BURST",
                "CLOSED_FIST": "FIST_LOCK",
                "TWO_FINGERS": "TWO_FINGER_PULSE",
            }
            discrete_event = event_map.get(self._stable_gesture)
        elif self._stable_gesture in ("NONE", "RELAXED", "INDEX_POINT"):
            self._last_discrete_gesture = "NONE"

        return self._stable_gesture, discrete_event

    def _process_detection(self, frame: Optional[np.ndarray], results: Any, t_now: float, proc_ms: float = 0.0):
        raw_hands = getattr(results, "hand_landmarks", []) or []
        handedness_list = getattr(results, "handedness", []) or []
        fh, fw = frame.shape[:2] if frame is not None else (480, 640)

        processed_hands: List[SingleHandInfo] = []
        fingertip_pts: List[Tuple[float, float, float]] = []
        palm_pts: List[Tuple[float, float, float]] = []

        dx, dy = 0.0, 0.0
        zoom_factor = 1.0
        primary_roll = 0.0
        overall_depth = 1.0
        raw_active_gesture = "NONE"
        gesture_event = None
        pointer_pt: Optional[Tuple[float, float, float]] = None
        pinch_pt: Optional[Tuple[float, float, float]] = None
        pinch_dist_norm = 1.0

        pinch_thresh = float(self.cfg.get("gesture_pinch_threshold", 0.42))
        n_hands = len(raw_hands)

        for i, landmarks in enumerate(raw_hands[:2]):
            coords = np.array([[lm.x, lm.y, lm.z] for lm in landmarks], dtype=np.float32)
            smoothed = self.smoothers[i].filter(coords, t_now)

            h_label = "Right"
            if i < len(handedness_list) and handedness_list[i]:
                h_label = handedness_list[i][0].category_name

            p_center = (smoothed[0] + smoothed[5] + smoothed[17]) / 3.0
            wrist_pt = smoothed[0]
            hand_size = float(np.linalg.norm(smoothed[9] - smoothed[0]))

            v_arm = smoothed[9][:2] - smoothed[0][:2]
            roll = float(math.atan2(v_arm[0], -v_arm[1]))
            pitch = float(smoothed[9][2] - smoothed[0][2])

            ext_index = np.linalg.norm(smoothed[8] - smoothed[0]) > np.linalg.norm(smoothed[6] - smoothed[0]) * 1.10
            ext_middle = np.linalg.norm(smoothed[12] - smoothed[0]) > np.linalg.norm(smoothed[10] - smoothed[0]) * 1.10
            ext_ring = np.linalg.norm(smoothed[16] - smoothed[0]) > np.linalg.norm(smoothed[14] - smoothed[0]) * 1.10
            ext_pinky = np.linalg.norm(smoothed[20] - smoothed[0]) > np.linalg.norm(smoothed[18] - smoothed[0]) * 1.10
            ext_thumb = np.linalg.norm(smoothed[4] - smoothed[17]) > np.linalg.norm(smoothed[3] - smoothed[17]) * 1.15

            fingers_ext = [bool(ext_thumb), bool(ext_index), bool(ext_middle), bool(ext_ring), bool(ext_pinky)]

            spread = float((
                np.linalg.norm(smoothed[4] - smoothed[8]) +
                np.linalg.norm(smoothed[8] - smoothed[12]) +
                np.linalg.norm(smoothed[12] - smoothed[16]) +
                np.linalg.norm(smoothed[16] - smoothed[20])
            ) / (4.0 * max(1e-3, hand_size)))

            pinch_dist = float(np.linalg.norm(smoothed[4] - smoothed[8]) / max(1e-3, hand_size))
            is_pinch = pinch_dist < pinch_thresh
            pinch_mid = (float((smoothed[4][0] + smoothed[8][0]) / 2.0),
                         float((smoothed[4][1] + smoothed[8][1]) / 2.0),
                         float((smoothed[4][2] + smoothed[8][2]) / 2.0))
            idx_tip = (float(smoothed[8][0]), float(smoothed[8][1]), float(smoothed[8][2]))

            num_ext = sum(fingers_ext)
            if num_ext == 0 or (num_ext == 1 and ext_thumb and not is_pinch and hand_size > 0.05):
                g = "CLOSED_FIST"
            elif is_pinch:
                g = "PINCH"
            elif num_ext >= 4 and spread > 0.40:
                g = "OPEN_PALM"
            elif ext_index and ext_middle and not ext_ring and not ext_pinky:
                g = "TWO_FINGERS"
            elif ext_index and not ext_middle and not ext_ring and not ext_pinky:
                g = "INDEX_POINT"
            else:
                g = "RELAXED"

            single_info = SingleHandInfo(
                landmarks=coords,
                smoothed_landmarks=smoothed,
                palm_center=(float(p_center[0]), float(p_center[1]), float(p_center[2])),
                wrist=(float(wrist_pt[0]), float(wrist_pt[1]), float(wrist_pt[2])),
                hand_size=hand_size,
                roll_angle=roll,
                pitch_angle=pitch,
                fingers_extended=fingers_ext,
                finger_spread=spread,
                is_pinch=is_pinch,
                pinch_distance=pinch_dist,
                pinch_point=pinch_mid,
                pointer_point=idx_tip,
                gesture=g,
                handedness=h_label,
            )
            processed_hands.append(single_info)

            palm_pts.append((float(p_center[0]), float(p_center[1]), float(p_center[2])))
            for idx_t in (4, 8, 12, 16, 20):
                if fingers_ext[(idx_t // 4) - 1] or is_pinch:
                    pt = smoothed[idx_t]
                    fingertip_pts.append((float(pt[0]), float(pt[1]), float(pt[2])))

            if frame is not None:
                for a, b in HAND_CONNECTIONS:
                    p1 = (int(smoothed[a][0] * fw), int(smoothed[a][1] * fh))
                    p2 = (int(smoothed[b][0] * fw), int(smoothed[b][1] * fh))
                    cv2.line(frame, p1, p2, (0, 230, 255), 1, cv2.LINE_AA)
                for pt in smoothed:
                    cv2.circle(frame, (int(pt[0] * fw), int(pt[1] * fh)), 2, (255, 255, 255), -1, cv2.LINE_AA)
                if is_pinch:
                    cv2.circle(frame, (int(pinch_mid[0] * fw), int(pinch_mid[1] * fh)), 7, (0, 140, 255), 2, cv2.LINE_AA)

        if n_hands == 2:
            h1, h2 = processed_hands[0], processed_hands[1]
            pointer_pt = h1.pointer_point
            pinch_pt = h1.pinch_point if h1.is_pinch else (h2.pinch_point if h2.is_pinch else None)
            pinch_dist_norm = min(h1.pinch_distance, h2.pinch_distance)
            if h1.gesture == "OPEN_PALM" and h2.gesture == "OPEN_PALM":
                raw_active_gesture = "DUAL_OPEN_PALMS"
            elif h1.is_pinch and h2.is_pinch:
                d_pinch = math.hypot(h1.pinch_point[0] - h2.pinch_point[0], h1.pinch_point[1] - h2.pinch_point[1])
                if self.prev_pinch_dist:
                    zoom_factor = max(0.6, min(1.6, (d_pinch / max(1e-3, self.prev_pinch_dist)) ** 1.5))
                self.prev_pinch_dist = d_pinch
                raw_active_gesture = "DUAL_PINCH_ZOOM"
            else:
                self.prev_pinch_dist = None
                raw_active_gesture = f"{h1.gesture} + {h2.gesture}"

            p_mid_x = (h1.palm_center[0] + h2.palm_center[0]) / 2.0
            p_mid_y = (h1.palm_center[1] + h2.palm_center[1]) / 2.0
            if self.prev_palm_pos[0]:
                dx = p_mid_x - self.prev_palm_pos[0][0]
                dy = p_mid_y - self.prev_palm_pos[0][1]
            self.prev_palm_pos[0] = (p_mid_x, p_mid_y)
            primary_roll = (h1.roll_angle + h2.roll_angle) / 2.0
            overall_depth = (h1.hand_size + h2.hand_size) / 2.0

        elif n_hands == 1:
            h1 = processed_hands[0]
            self.prev_pinch_dist = None
            raw_active_gesture = h1.gesture
            primary_roll = h1.roll_angle
            overall_depth = h1.hand_size
            pointer_pt = h1.pointer_point
            pinch_pt = h1.pinch_point if h1.is_pinch else None
            pinch_dist_norm = h1.pinch_distance

            px, py = h1.palm_center[0], h1.palm_center[1]
            if self.prev_palm_pos[0]:
                raw_dx = px - self.prev_palm_pos[0][0]
                raw_dy = py - self.prev_palm_pos[0][1]
                if abs(raw_dx) > 0.0018 or abs(raw_dy) > 0.0018:
                    dx, dy = raw_dx, raw_dy
            self.prev_palm_pos[0] = (px, py)

            self.swipe_history.append((t_now, px))
            self.swipe_history = [(t, x) for t, x in self.swipe_history if t_now - t <= 0.35]
            if len(self.swipe_history) >= 4 and (t_now - self.last_event_time > 0.65):
                dt = self.swipe_history[-1][0] - self.swipe_history[0][0]
                total_dx = self.swipe_history[-1][1] - self.swipe_history[0][1]
                if dt > 0.06:
                    vel = total_dx / dt
                    if vel > 1.3:
                        gesture_event = "SWIPE_RIGHT"
                        self.last_event_time = t_now
                    elif vel < -1.3:
                        gesture_event = "SWIPE_LEFT"
                        self.last_event_time = t_now
        else:
            self.prev_palm_pos[0] = None
            self._smooth_dx = 0.0
            self._smooth_dy = 0.0
            self.prev_pinch_dist = None
            self.smoothers[0].reset()
            self.smoothers[1].reset()

        if n_hands > 0:
            self._smooth_dx = 0.55 * dx + 0.45 * self._smooth_dx
            self._smooth_dy = 0.55 * dy + 0.45 * self._smooth_dy
            dx, dy = self._smooth_dx, self._smooth_dy

        stable_gesture, discrete_evt = self._stabilize_gesture(raw_active_gesture, t_now)
        if gesture_event is None:
            gesture_event = discrete_evt

        with self.lock:
            self.telemetry = TrackingTelemetry(
                hands_count=n_hands,
                hands=processed_hands,
                active_gesture=stable_gesture if n_hands > 0 else "NONE",
                gesture_event=gesture_event,
                drag_dx=dx,
                drag_dy=dy,
                zoom_factor=zoom_factor,
                hand_roll=primary_roll,
                hand_depth=overall_depth,
                fingertip_points=fingertip_pts,
                palm_points=palm_pts,
                pointer_point=pointer_pt,
                pinch_point=pinch_pt,
                pinch_distance=pinch_dist_norm,
                status_label=f"{n_hands} HAND(S) // {stable_gesture}" if n_hands > 0 else "SHOW HANDS",
                camera_ok=True,
                mediapipe_ok=True,
                error="",
                fps=self._current_fps,
                process_ms=proc_ms,
                confidence=0.88 if n_hands > 0 else 0.0,
                preview_frame=frame,
            )

    def poll(self) -> TrackingTelemetry:
        """Returns the latest tracking telemetry atomically."""
        with self.lock:
            return self.telemetry

    def stop(self):
        """Cleanly releases camera and background resources."""
        self.running = False
        if self.worker is not None and self.worker is not threading.current_thread():
            self.worker.join(timeout=2.0)
            if self.worker.is_alive():
                print("[HandTracking] Worker did not stop within 2 seconds")
        if self.cap is not None:
            try:
                self.cap.release()
            except Exception as e:
                print(f"[HandTracking] Camera cleanup error: {e}")
        self.cap = None
