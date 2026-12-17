import math
import os
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Optional
import urllib.request

if sys.platform == "win32":
    try:
        import ctypes
        from ctypes import wintypes
        # Suppress OS-level Bad Image and Critical Error modal dialogs so Python handles them cleanly
        flags = 0x0001 | 0x0002 | 0x8000
        ctypes.windll.kernel32.SetErrorMode(flags)
        try:
            ctypes.windll.kernel32.SetThreadErrorMode.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
            ctypes.windll.kernel32.SetThreadErrorMode.restype = wintypes.BOOL
            old_m = wintypes.DWORD()
            ctypes.windll.kernel32.SetThreadErrorMode(flags, ctypes.byref(old_m))
        except Exception:
            pass
    except Exception:
        pass

os.environ.setdefault("MPLCONFIGDIR", os.path.join(tempfile.gettempdir(), "matplotlib"))

if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

import cv2
import numpy as np

from modules.hand_tracking import HandTracker, TrackingTelemetry, SingleHandInfo
from modules.particles import ParticleSystem

# Resolution:  --sd (1280x720) | default (1280x800) | --hd (1920x1080)
if "--sd" in sys.argv:
    W, H = 1280, 720
elif "--hd" in sys.argv:
    W, H = 1920, 1080
else:
    W, H = 1280, 800
K = H / 720.0                    # scale factor for sizes/thickness
GLOW = [1.0]                     # glow strength (change live with [ and ])
WIN = "VISION"
F = 1.5 * H                      # focal length
AUTO_SPEED = 0.25                # rad/sec (slow continuous rotation)
ZOOM_MIN, ZOOM_MAX = 0.45, 3.6

# ---- BLUE palette (BGR) ----
C_BRIGHT = (255, 225, 110)
C_MID = (255, 160, 45)
C_DEEP = (215, 95, 20)
C_TEXT = (255, 235, 140)
C_WHITE = (255, 250, 235)
C_VIOLET = (235, 115, 155)

_SYS_TELEM = {"t": 0.0, "cpu": 0.0, "ram": 0.0}


def _get_system_telemetry():
    """Sample real CPU and RAM usage at 1 Hz (cached, zero render-loop overhead)."""
    now = time.time()
    if now - _SYS_TELEM["t"] >= 1.0:
        _SYS_TELEM["t"] = now
        try:
            import psutil
            _SYS_TELEM["cpu"] = psutil.cpu_percent(interval=None)
            _SYS_TELEM["ram"] = psutil.virtual_memory().percent
        except Exception:
            pass
    return _SYS_TELEM["cpu"], _SYS_TELEM["ram"]

import json

# ---- While Vision speaks the interface turns red (vision.py writes this file) ----
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_STATE_FILE = os.path.join(SCRIPT_DIR, "data", "vision_state.txt")
DATA_STATE_JSON = os.path.join(SCRIPT_DIR, "data", "vision_state.json")
TEMP_STATE_FILE = os.path.join(tempfile.gettempdir(), "vision_state.txt")


def _get_active_state_file():
    if os.path.isfile(DATA_STATE_FILE):
        return DATA_STATE_FILE
    return TEMP_STATE_FILE


_BLUE = dict(C_BRIGHT=C_BRIGHT, C_MID=C_MID, C_DEEP=C_DEEP, C_TEXT=C_TEXT, C_WHITE=C_WHITE)
_RED = dict(C_BRIGHT=(70, 70, 255), C_MID=(38, 42, 232), C_DEEP=(18, 22, 190),
            C_TEXT=(135, 145, 255), C_WHITE=(235, 240, 255))
RED_K = [0.0]                    # 0 = blue, 1 = red (smooth transition)
_state_cache = [0.0, False]
_state_data = {
    "state": "idle",
    "text": "",
    "result": "",
    "timestamp": 0.0
}


def get_vision_state_info():
    """Read full state info (every ~60 ms) from JSON or text file."""
    global _state_data
    now = time.time()
    if now - _state_cache[0] > 0.06:
        _state_cache[0] = now
        # Try JSON first
        if os.path.isfile(DATA_STATE_JSON):
            try:
                with open(DATA_STATE_JSON, "r", encoding="utf-8") as f:
                    _state_data = json.load(f)
                    _state_cache[1] = (_state_data.get("state") == "speaking")
                    return _state_data
            except Exception:
                pass

        # Fallback to text file
        state_file = _get_active_state_file()
        try:
            with open(state_file, "r", encoding="utf-8") as f:
                txt = f.read().strip()
            fresh = (now - os.path.getmtime(state_file)) < 120
            _state_data["state"] = txt if fresh else "idle"
            _state_cache[1] = (txt == "speaking" and fresh)
        except Exception:
            _state_cache[1] = False
    return _state_data


def vision_speaking():
    """Read the state file (every ~60 ms). True if it says 'speaking' and is fresh."""
    get_vision_state_info()
    return _state_cache[1]


def set_palette(k):
    """Blend blue <-> red. Drawing functions read these globals at call time."""
    g = globals()
    for name in _BLUE:
        g[name] = tuple(int(_BLUE[name][i] * (1 - k) + _RED[name][i] * k) for i in range(3))


def col(c, b=1.0):
    return tuple(int(max(0, min(255, v * b))) for v in c)


def mix(c, w, a):
    """Mix colour c towards w (white) by amount a."""
    a = max(0.0, min(1.0, a))
    return tuple(int(c[i] * (1 - a) + w[i] * a) for i in range(3))


random.seed(7)
rng = np.random.default_rng(7)


# ------------------------------------------------------------------ geometry
def rot_x(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])


def rot_y(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def rot_z(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])


def icosphere(sub=1):
    t = (1 + 5 ** 0.5) / 2
    v = [(-1, t, 0), (1, t, 0), (-1, -t, 0), (1, -t, 0), (0, -1, t), (0, 1, t),
         (0, -1, -t), (0, 1, -t), (t, 0, -1), (t, 0, 1), (-t, 0, -1), (-t, 0, 1)]
    f = [(0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11), (1, 5, 9),
         (5, 11, 4), (11, 10, 2), (10, 7, 6), (7, 1, 8), (3, 9, 4), (3, 4, 2),
         (3, 2, 6), (3, 6, 8), (3, 8, 9), (4, 9, 5), (2, 4, 11), (6, 2, 10),
         (8, 6, 7), (9, 8, 1)]
    verts = [np.array(p, float) / np.linalg.norm(p) for p in v]
    cache = {}

    def mid(a, b):
        k = (min(a, b), max(a, b))
        if k in cache:
            return cache[k]
        p = verts[a] + verts[b]
        verts.append(p / np.linalg.norm(p))
        cache[k] = len(verts) - 1
        return cache[k]

    for _ in range(sub):
        nf = []
        for a, b, c in f:
            ab, bc, ca = mid(a, b), mid(b, c), mid(c, a)
            nf += [(a, ab, ca), (b, bc, ab), (c, ca, bc), (ab, bc, ca)]
        f = nf
    edges = set()
    for a, b, c in f:
        for p, q in ((a, b), (b, c), (c, a)):
            edges.add((min(p, q), max(p, q)))
    return np.array(verts), np.array(sorted(edges))


CORE_V, CORE_E = icosphere(1)
INNER_V, INNER_E = icosphere(0)

# Small faceted crystal at the centre.
CRYSTAL_V = np.array([
    (0, 1, 0), (1, 0, 0), (0, 0, 1),
    (-1, 0, 0), (0, 0, -1), (0, -1, 0)
], dtype=float)
CRYSTAL_F = [(0, 1, 2), (0, 2, 3), (0, 3, 4), (0, 4, 1),
             (5, 2, 1), (5, 3, 2), (5, 4, 3), (5, 1, 4)]
CRYSTAL_E = sorted({tuple(sorted(edge)) for face in CRYSTAL_F
                    for edge in ((face[0], face[1]), (face[1], face[2]), (face[2], face[0]))})

# latitude rings (dense near the equator)
u = np.linspace(-1, 1, 24)
LAT_ANG = np.sign(u) * (np.abs(u) ** 1.6) * 1.35
_a = np.linspace(0, 2 * math.pi, 72)
LAT_RINGS = [np.stack([math.cos(g) * np.cos(_a), np.full_like(_a, math.sin(g)),
                       math.cos(g) * np.sin(_a)], 1) for g in LAT_ANG]

# fine circle (more points for smooth outer rings)
_b = np.linspace(0, 2 * math.pi, 181)
UNIT_CIRCLE = np.stack([np.cos(_b), np.zeros_like(_b), np.sin(_b)], 1)

# Gyroscope rings: (radius, tilt_x, tilt_z, spin speed, comet speed, comet tail)
GYROS = [
    (1.00, 1.15, 0.00, 0.30, 0.22, 0.20),
    (1.00, 0.35, 1.05, -0.24, -0.17, 0.20),
    (1.00, -0.75, -0.80, 0.18, 0.27, 0.16),
    (1.24, 0.55, 0.35, -0.10, 0.12, 0.10),
]

# tilted orbits
ORBITS = []
for _ in range(8):
    a = rng.uniform(0.3, 0.75)
    b = a * rng.uniform(0.45, 0.85)
    R_ = rot_x(rng.uniform(0, 3.14)) @ rot_y(rng.uniform(0, 3.14)) @ rot_z(rng.uniform(0, 3.14))
    pts = np.stack([a * np.cos(_a), b * np.sin(_a), np.zeros_like(_a)], 1)
    ORBITS.append((pts @ R_.T, rng.uniform(0.08, 0.22) * rng.choice([-1, 1])))


def fib_sphere(n):
    i = np.arange(n) + 0.5
    phi = np.arccos(1 - 2 * i / n)
    th = math.pi * (1 + 5 ** 0.5) * i
    return np.stack([np.cos(th) * np.sin(phi), np.cos(phi), np.sin(th) * np.sin(phi)], 1)


SHELL = fib_sphere(340)


def rand_dirs(n):
    v = rng.normal(size=(n, 3))
    return v / np.linalg.norm(v, axis=1, keepdims=True)


NODES = rand_dirs(18) * rng.uniform(1.9, 3.25, (18, 1))
STARS = rand_dirs(48) * rng.uniform(2.1, 4.1, (48, 1))

TOKENS = ["0xFF3A", "TLS 1.3", "AES-256", "RSA 4096", "SYNC OK", "200 OK", "ACK", ">>> RDY",
          "sys.init()", "malloc()", "fork()", "exec()", "spawn()", "void*", "fn main", "impl Orb",
          "arc::new", "async ()", "use std", "ptr_ref", "mutex.lk", "kernel.d", "core.0", "hash256",
          "SIGTERM", "01101001", "10110100", "IRQ 0x7", "DMA xfer", "TCP/SYN", "HTTP/2", "eth0: UP",
          "pipe |>", "::bind", ".unwrap", "chmod +x", "HEAP 4K", "REG EAX", "PATCH /", ">> SCAN", "FAULT 0",
          "latency"]
LAB_DIR = rand_dirs(140)
LAB_DIR[:, 1] *= 0.85
LAB_POS = LAB_DIR * (0.35 + 0.72 * rng.random((140, 1)) ** 0.5)
LAB_TXT = [random.choice(TOKENS) for _ in range(140)]


# ------------------------------------------------------------------ rendering
def project(P, R, camd):
    c = P @ R.T
    depth = np.maximum(camd + c[:, 2], 0.12)
    s = F / depth
    ox = S.get("offset_x", 0.0)
    oy = S.get("offset_y", 0.0)
    x = np.clip(W / 2 + c[:, 0] * s + ox, -30000, 30000)
    y = np.clip(H / 2 - c[:, 1] * s + oy, -30000, 30000)
    return x, y, s, c[:, 2]


def poly(layer, P, R, camd, color, th=1):
    x, y, _, _ = project(P, R, camd)
    pts = np.stack([x, y], 1).astype(np.int32).reshape(-1, 1, 2)
    cv2.polylines(layer, [pts], False, color, th, cv2.LINE_AA)


def shaded_ring(layer, glow, P, R, camd, color, th, gth, bmin, bmax, t=0.0, speed=0.0, tail=0.15):
    """Thin depth-shaded ring: front side bright, back side dim.
    If speed != 0 a glowing comet (white-hot head + tail) travels around the ring.
    Core line goes on `layer` (sharp), halo goes on `glow` (for bloom)."""
    x, y, s, z = project(P, R, camd)
    n = len(P) - 1
    xs = x.astype(np.int32).tolist()
    ys = y.astype(np.int32).tolist()
    zm = (z[:-1] + z[1:]) * 0.5
    front = np.clip(0.5 - zm / 2.0, 0.0, 1.0)
    br = bmin + (bmax - bmin) * front
    boost = np.zeros(n)
    head = 0
    if speed:
        head_f = ((t * speed) % 1.0) * n
        d = (head_f - np.arange(n)) % n
        boost = np.clip(1.0 - d / max(1.0, tail * n), 0.0, 1.0) ** 1.5
        head = int(head_f) % n
    brl, bol = br.tolist(), boost.tolist()
    for i in range(n):
        bo = bol[i]
        c = col(mix(color, C_WHITE, 0.35 + bo * 0.6), brl[i] + bo * 0.9)
        p1, p2 = (xs[i], ys[i]), (xs[i + 1], ys[i + 1])
        cv2.line(layer, p1, p2, c, th + (1 if bo > 0.55 else 0), cv2.LINE_AA)
        if gth:
            cv2.line(glow, p1, p2, col(color, brl[i] * 0.85 + bo * 1.1), gth, cv2.LINE_AA)
    if speed:
        hp, hb = (xs[head], ys[head]), brl[head]
        r1 = max(2, int(2.2 * K))
        cv2.circle(glow, hp, r1 * 4, col(C_BRIGHT, 0.5 + hb * 0.8), -1, cv2.LINE_AA)
        cv2.circle(layer, hp, r1, col(C_WHITE, 0.6 + hb), -1, cv2.LINE_AA)


def tick_ring(layer, glow, R, camd, radius, n, t, tilt, spin, color, bmin, bmax, yoff=0.0):
    """Clock / scale style ring with tick marks."""
    k = np.arange(n)
    ang = k * 2 * math.pi / n + spin * t
    ln = np.where(k % 10 == 0, 0.075, np.where(k % 5 == 0, 0.045, 0.022))
    ca, sa = np.cos(ang), np.sin(ang)
    inner = np.stack([radius * ca, np.zeros(n), radius * sa], 1) @ tilt.T
    outer = np.stack([(radius + ln) * ca, np.zeros(n), (radius + ln) * sa], 1) @ tilt.T
    inner[:, 1] += yoff
    outer[:, 1] += yoff
    x1, y1, _, z1 = project(inner, R, camd)
    x2, y2, _, _ = project(outer, R, camd)
    front = np.clip(0.5 - z1 / 2.0, 0.0, 1.0)
    for i in range(n):
        longt = (i % 10 == 0)
        b = bmin + (bmax - bmin) * front[i] * (1.0 if longt else 0.7)
        p1, p2 = (int(x1[i]), int(y1[i])), (int(x2[i]), int(y2[i]))
        cv2.line(layer, p1, p2, col(mix(color, C_WHITE, 0.3), b), 1, cv2.LINE_AA)
        if longt:
            cv2.line(glow, p1, p2, col(color, b * 0.9), max(2, int(2 * K)), cv2.LINE_AA)


def draw_hud(layer, glow, center, rad, t, zoom):
    """Screen-space rotating HUD arcs + tick marks around the sphere."""
    if rad < 30 or rad > 4 * W:
        return
    th2 = max(2, int(2 * K))
    r1 = int(rad * 1.40)
    for i in range(12):
        a0 = i * 30 + t * 10
        cv2.ellipse(layer, center, (r1, r1), 0, a0, a0 + 20, col(C_MID, 0.75), 1, cv2.LINE_AA)
    r2 = int(rad * 1.48)
    for i in range(3):
        a0 = i * 120 - t * 16
        cv2.ellipse(layer, center, (r2, r2), 0, a0, a0 + 62, col(C_WHITE, 0.95), 1, cv2.LINE_AA)
        cv2.ellipse(glow, center, (r2, r2), 0, a0, a0 + 62, col(C_BRIGHT, 1.0), th2 * 2, cv2.LINE_AA)
    r3 = rad * 1.56
    for i in range(72):
        a = math.radians(i * 5 + t * 4)
        ln = (9 if i % 6 == 0 else 4) * K
        ca, sa = math.cos(a), math.sin(a)
        p1 = (int(center[0] + ca * r3), int(center[1] + sa * r3))
        p2 = (int(center[0] + ca * (r3 + ln)), int(center[1] + sa * (r3 + ln)))
        cv2.line(layer, p1, p2, col(C_BRIGHT, 0.55 if i % 6 else 0.9), 1, cv2.LINE_AA)


def draw_title(layer, glow, t):
    """'VISION' title at the top centre: neon text with glow."""
    text = "V I S I O N"
    fs = 1.05 * K
    th = max(1, int(2 * K))
    (tw, tht), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, fs, th)
    x0 = int(W / 2 - tw / 2)
    y0 = int(28 * K + tht + 14 * K)
    pulse = 0.88 + 0.12 * math.sin(t * 2.0)
    cv2.putText(glow, text, (x0, y0), cv2.FONT_HERSHEY_SIMPLEX, fs,
                col(C_BRIGHT, 1.0 * pulse), th + max(3, int(3 * K)), cv2.LINE_AA)
    cv2.putText(layer, text, (x0, y0), cv2.FONT_HERSHEY_SIMPLEX, fs,
                col(mix(C_BRIGHT, C_WHITE, 0.55), pulse), th, cv2.LINE_AA)
    # thin side lines
    ly = y0 - tht // 2
    gap, ln = int(26 * K), int(150 * K)
    for sgn in (-1, 1):
        xa = int(W / 2 + sgn * (tw / 2 + gap))
        xb = xa + sgn * ln
        cv2.line(layer, (xa, ly), (xb, ly), col(C_BRIGHT, 0.8 * pulse), 1, cv2.LINE_AA)
        cv2.line(glow, (xa, ly), (xb, ly), col(C_BRIGHT, 0.8 * pulse), max(3, int(3 * K)), cv2.LINE_AA)
        cv2.circle(layer, (xa, ly), max(2, int(2.5 * K)), col(C_WHITE, 1.0), -1, cv2.LINE_AA)


def draw_status_panel(layer, glow, t):
    """Draws sleek sci-fi HUD status bar in top subheader showing state, recognized speech, and results without colliding with bottom console."""
    info = get_vision_state_info()
    st = str(info.get("state", "idle")).lower()

    state_labels = {
        "idle": "STANDBY // READY",
        "monitoring": "STANDBY // CLAP OR SAY 'HEY VISION'",
        "sleep": "SLEEP MODE // CLAP TO WAKE",
        "clap_detected": "CLAP DETECTED // ACTIVATING",
        "wake_word_detected": "WAKE PHRASE // ACTIVATING",
        "activating": "VISION ONLINE // SYSTEMS OPTIMAL",
        "listening": "LISTENING // CONVERSATION ACTIVE",
        "dictation": "DICTATION MODE // RECORDING SPEECH",
        "processing": "PROCESSING SPEECH...",
        "understanding": "UNDERSTANDING INTENT...",
        "thinking": "THINKING...",
        "searching": "SEARCHING SOURCES...",
        "generating": "THINKING // GENERATING AI RESPONSE...",
        "executing": "EXECUTING TASK...",
        "speaking": "VISION SPEAKING...",
        "interrupted": "SPEECH INTERRUPTED // READY",
        "mic_error": "MICROPHONE UNAVAILABLE",
        "error": "SYSTEM NOTICE",
    }
    status_text = state_labels.get(st, f"STATUS: {st.upper()}")
    gesture_st = S.get("gesture_label", "")
    if gesture_st:
        status_text = f"{status_text}  //  {gesture_st}"

    pulse = 0.82 + 0.18 * math.sin(t * 3.5 if st in ("listening", "speaking", "generating", "clap_detected", "searching") else t * 1.5)
    fs = 0.44 * K
    th = max(1, int(1.2 * K))

    # Center position in top subheader (below VISION title)
    (tw, tht), _ = cv2.getTextSize(status_text, cv2.FONT_HERSHEY_SIMPLEX, fs, th)
    x0 = int(W / 2 - tw / 2)
    y0 = int(74 * K)

    badge_col = (70, 85, 255) if "error" in st else (C_VIOLET if st in ("searching", "generating", "processing") else C_BRIGHT)
    cv2.putText(glow, status_text, (x0, y0), cv2.FONT_HERSHEY_SIMPLEX, fs,
                col(badge_col, 0.9 * pulse), th + max(2, int(2 * K)), cv2.LINE_AA)
    cv2.putText(layer, status_text, (x0, y0), cv2.FONT_HERSHEY_SIMPLEX, fs,
                col(mix(badge_col, C_WHITE, 0.65), pulse), th, cv2.LINE_AA)

    bw = tw + int(32 * K)
    bx1, bx2 = int(W / 2 - bw / 2), int(W / 2 + bw / 2)
    by = y0 - tht // 2
    cv2.line(layer, (bx1, by - 5), (bx1, by + 5), col(badge_col, pulse), 1, cv2.LINE_AA)
    cv2.line(layer, (bx2, by - 5), (bx2, by + 5), col(badge_col, pulse), 1, cv2.LINE_AA)

    heard_text = info.get("text", "").strip()
    if heard_text and (time.time() - info.get("timestamp", 0) < 15.0):
        h_fs = 0.38 * K
        sub_text = f'"{heard_text[:64]}"'
        (stw, stht), _ = cv2.getTextSize(sub_text, cv2.FONT_HERSHEY_SIMPLEX, h_fs, 1)
        sx0 = int(W / 2 - stw / 2)
        sy0 = y0 + int(18 * K)
        cv2.putText(layer, sub_text, (sx0, sy0), cv2.FONT_HERSHEY_SIMPLEX, h_fs,
                    col(C_TEXT, 0.85), 1, cv2.LINE_AA)


def draw_system_telemetry_panel(img, K, telemetry=None):
    """Top-right glassmorphic telemetry card showing genuine clock, CPU, RAM, Mic, and Optics status."""
    pw = int(205 * K)
    ph = int(96 * K)
    if pw < 110 or W < pw * 3:
        return
    x2 = W - int(22 * K)
    x1 = x2 - pw
    y1 = int(22 * K)
    y2 = y1 + ph
    r = int(8 * K)

    overlay = img.copy()
    draw_rounded_rect(overlay, x1, y1, x2, y2, (10, 14, 24), r, -1)
    cv2.addWeighted(overlay, 0.72, img, 0.28, 0, img)
    draw_rounded_rect(img, x1, y1, x2, y2, col(C_MID, 0.45), r, 1)
    cv2.line(img, (x1 + r, y1 + 1), (x2 - r, y1 + 1), col(C_BRIGHT, 0.55), 1)

    now_dt = time.localtime()
    t_str = time.strftime("%H:%M:%S", now_dt)
    d_str = time.strftime("%a %d %b", now_dt).upper()
    cpu_pct, ram_pct = _get_system_telemetry()

    info = get_vision_state_info()
    mic_raw = str(info.get("mic_state", "STANDBY")).upper()[:18]
    cam_ok = getattr(telemetry, "camera_ok", False) if telemetry else False
    mp_ok = getattr(telemetry, "mediapipe_ok", False) if telemetry else False
    optics_txt = f"ACTIVE ({telemetry.fps:.0f}FPS)" if (cam_ok and mp_ok) else ("CAM ONLY" if cam_ok else "OFFLINE")

    px = x1 + int(10 * K)
    fs_hdr = 0.36 * K
    fs_row = 0.31 * K
    cv2.putText(img, t_str, (px, y1 + int(20 * K)), cv2.FONT_HERSHEY_SIMPLEX, fs_hdr, col(C_WHITE, 0.95), 1, cv2.LINE_AA)
    cv2.putText(img, d_str, (x2 - int(76 * K), y1 + int(20 * K)), cv2.FONT_HERSHEY_SIMPLEX, fs_row, col(C_TEXT, 0.80), 1, cv2.LINE_AA)
    cv2.line(img, (px, y1 + int(27 * K)), (x2 - int(10 * K), y1 + int(27 * K)), col(C_MID, 0.30), 1)

    cv2.putText(img, f"CPU {cpu_pct:4.0f}%   RAM {ram_pct:4.0f}%", (px, y1 + int(44 * K)),
                cv2.FONT_HERSHEY_SIMPLEX, fs_row, col(C_BRIGHT, 0.90), 1, cv2.LINE_AA)
    cv2.putText(img, f"MIC: {mic_raw}", (px, y1 + int(62 * K)),
                cv2.FONT_HERSHEY_SIMPLEX, fs_row, col(C_TEXT, 0.85), 1, cv2.LINE_AA)
    opt_col = (0, 230, 170) if (cam_ok and mp_ok) else col(C_MID, 0.85)
    cv2.putText(img, f"OPTICS: {optics_txt}", (px, y1 + int(80 * K)),
                cv2.FONT_HERSHEY_SIMPLEX, fs_row, opt_col, 1, cv2.LINE_AA)


_BG = {}


def get_bg(k=0.0):
    key = (W, H)
    if key not in _BG:
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        d = np.sqrt(((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2)
        g = np.clip(1.0 - d * 0.85, 0, 1) ** 2
        blue = np.zeros((H, W, 3), np.uint8)
        blue[..., 0] = (g * 34 + 4).astype(np.uint8)
        blue[..., 1] = (g * 12 + 2).astype(np.uint8)
        blue[..., 2] = (g * 4 + 1).astype(np.uint8)
        red = np.zeros((H, W, 3), np.uint8)
        red[..., 0] = (g * 3 + 1).astype(np.uint8)
        red[..., 1] = (g * 5 + 1).astype(np.uint8)
        red[..., 2] = (g * 34 + 4).astype(np.uint8)
        # Pre-bake subtle scanline and HUD corner brackets at zero per-frame cost
        for arr, bcol in ((blue, (140, 95, 35)), (red, (40, 45, 145))):
            arr[::4] = (arr[::4].astype(np.float32) * 0.92).astype(np.uint8)
            m = max(12, int(14 * K))
            ln = max(18, int(28 * K))
            for cx, cy, sx, sy in ((m, m, 1, 1), (W - m, m, -1, 1), (m, H - m, 1, -1), (W - m, H - m, -1, -1)):
                cv2.line(arr, (cx, cy), (cx + sx * ln, cy), bcol, 1, cv2.LINE_AA)
                cv2.line(arr, (cx, cy), (cx, cy + sy * ln), bcol, 1, cv2.LINE_AA)
        _BG.clear()
        _BG[key] = (blue, red)
    blue, red = _BG[key]
    if k < 0.01:
        return blue
    if k > 0.99:
        return red
    return cv2.addWeighted(blue, 1.0 - k, red, k, 0)


def draw_fingertip_beacons(layer, glow, fingertips, center, K):
    """Draws holographic tracking reticles and targeting beams at active fingertips."""
    for pt in fingertips:
        fx = int(pt[0] * W)
        fy = int(pt[1] * H)
        if 0 <= fx < W and 0 <= fy < H:
            r1 = max(8, int(13 * K))
            cv2.circle(glow, (fx, fy), r1, C_BRIGHT, max(2, int(2 * K)), cv2.LINE_AA)
            cv2.circle(layer, (fx, fy), r1, col(C_BRIGHT, 0.85), 1, cv2.LINE_AA)
            cv2.circle(layer, (fx, fy), max(2, int(2.5 * K)), (255, 255, 255), -1, cv2.LINE_AA)
            tick = int(5 * K)
            cv2.line(layer, (fx - r1 - tick, fy), (fx - r1 + 2, fy), C_BRIGHT, 1, cv2.LINE_AA)
            cv2.line(layer, (fx + r1 - 2, fy), (fx + r1 + tick, fy), C_BRIGHT, 1, cv2.LINE_AA)
            cv2.line(layer, (fx, fy - r1 - tick), (fx, fy - r1 + 2), C_BRIGHT, 1, cv2.LINE_AA)
            cv2.line(layer, (fx, fy + r1 - 2), (fx, fy + r1 + tick), C_BRIGHT, 1, cv2.LINE_AA)
            # Subtle targeting beam to center
            cv2.line(layer, (fx, fy), center, col(C_MID, 0.22), 1, cv2.LINE_AA)


def draw_camera_pip(img, preview_frame, K, telemetry=None):
    """Draws a sleek semi-transparent sci-fi tracking HUD box in top-left corner (or truthful camera status)."""
    if not S.get("show_camera", True):
        return
    x1, y1 = int(24 * K), int(24 * K)
    if preview_frame is None:
        if telemetry is not None and not getattr(telemetry, "camera_ok", True):
            status_lbl = getattr(telemetry, "status_label", "CAMERA UNAVAILABLE")
            cv2.rectangle(img, (x1, y1), (x1 + int(220 * K), y1 + int(26 * K)), col(C_DEEP, 0.7), -1)
            cv2.rectangle(img, (x1, y1), (x1 + int(220 * K), y1 + int(26 * K)), (40, 60, 220), 1, cv2.LINE_AA)
            cv2.putText(img, f"OPTICS // {status_lbl}", (x1 + 6, y1 + int(17 * K)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.32 * K, (140, 170, 255), 1, cv2.LINE_AA)
        return
    pip_w = int(170 * K)
    pip_h = int(128 * K)
    if pip_w <= 30 or pip_h <= 30 or pip_w + 30 >= W or pip_h + 30 >= H:
        return
    small_cam = cv2.resize(preview_frame, (pip_w, pip_h), interpolation=cv2.INTER_AREA)
    tinted = (small_cam.astype(np.float32) * [1.1, 0.9, 0.6]).clip(0, 255).astype(np.uint8)
    x2, y2 = x1 + pip_w, y1 + pip_h
    img[y1:y2, x1:x2] = cv2.addWeighted(img[y1:y2, x1:x2], 0.35, tinted, 0.65, 0)
    cv2.rectangle(img, (x1, y1), (x2, y2), C_MID, 1, cv2.LINE_AA)
    fps_txt = f" {telemetry.fps:.0f}FPS" if telemetry and getattr(telemetry, "fps", 0) > 0 else ""
    lbl = f"HAND OPTICS{fps_txt} (C: toggle)"
    cv2.putText(img, lbl, (x1 + 4, y1 - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.30 * K, C_BRIGHT, 1, cv2.LINE_AA)


def apply_hand_telemetry_to_hud(telemetry, state_dict, w, h, dt, now, particle_system=None, last_burst_time=0.0):
    """Apply hand tracking telemetry to holographic state smoothly; returns updated last_burst_time."""
    if telemetry.hands_count > 0:
        state_dict["gesture_label"] = telemetry.active_gesture if telemetry.active_gesture != "NONE" else f"{telemetry.hands_count} HAND(S)"

        # Smooth palm roll/tilt
        target_roll = -telemetry.hand_roll * 0.8
        state_dict["roll"] += (target_roll - state_dict["roll"]) * min(1.0, dt * 5.0)

        # Hologram translation tracking primary palm position
        if telemetry.palm_points:
            px, py, _ = telemetry.palm_points[0]
            state_dict["target_offset_x"] = (px - 0.5) * w * 0.45
            state_dict["target_offset_y"] = (py - 0.5) * h * 0.45

        # Hand proximity -> smooth subtle zoom response
        if telemetry.hands_count == 1 and telemetry.hand_depth > 0.02:
            prox_zoom = clampz(0.82 + telemetry.hand_depth * 1.55)
            state_dict["zoom_t"] += (prox_zoom - state_dict["zoom_t"]) * min(1.0, dt * 3.0)

        # Two-hand pinch zoom
        if abs(telemetry.zoom_factor - 1.0) > 1e-4:
            state_dict["zoom_t"] = clampz(state_dict["zoom_t"] * telemetry.zoom_factor)

        # Closed fist -> focus/lock (damp rotation smoothly)
        if telemetry.active_gesture == "CLOSED_FIST":
            state_dict["vyaw"] *= max(0.0, 1.0 - dt * 6.0)
            state_dict["vpitch"] *= max(0.0, 1.0 - dt * 6.0)

        # Open palm burst
        if telemetry.active_gesture in ("OPEN_PALM", "DUAL_OPEN_PALMS"):
            if particle_system is not None and now - last_burst_time > 0.45:
                particle_system.trigger_burst(0.85)
                last_burst_time = now

        # Discrete debounced gesture events
        cx = w / 2 + state_dict["offset_x"]
        cy = h / 2 + state_dict["offset_y"]
        if telemetry.gesture_event == "SWIPE_RIGHT":
            state_dict["vyaw"] += 3.5
            if particle_system is not None:
                particle_system.trigger_ripple(cx, cy, max_radius=320.0, color=(255, 235, 140))
        elif telemetry.gesture_event == "SWIPE_LEFT":
            state_dict["vyaw"] -= 3.5
            if particle_system is not None:
                particle_system.trigger_ripple(cx, cy, max_radius=320.0, color=(140, 235, 255))
        elif telemetry.gesture_event == "PINCH_SELECT" and particle_system is not None:
            px_s = int(telemetry.pinch_point[0] * w) if telemetry.pinch_point else cx
            py_s = int(telemetry.pinch_point[1] * h) if telemetry.pinch_point else cy
            particle_system.trigger_ripple(px_s, py_s, max_radius=180.0, color=(0, 230, 255))
        elif telemetry.gesture_event == "TWO_FINGER_PULSE" and particle_system is not None:
            particle_system.trigger_ripple(cx, cy, max_radius=240.0, color=(255, 220, 110))
    else:
        state_dict["gesture_label"] = ""
        state_dict["target_offset_x"] = 0.0
        state_dict["target_offset_y"] = 0.0
        state_dict["roll"] += (0.0 - state_dict["roll"]) * min(1.0, dt * 4.0)
        state_dict["zoom_t"] += (1.0 - state_dict["zoom_t"]) * min(1.0, dt * 2.5)
    return last_burst_time


def render(yaw, pitch, zoom, t, particle_system=None, telemetry=None):
    roll = S.get("roll", 0.0)
    R = rot_z(roll) @ rot_x(pitch) @ rot_y(yaw)
    camd = 4.0 / zoom
    base = F / 4.0
    T1 = max(1, round(0.6 * K))      # fine single line
    T2 = max(2, round(2 * K))        # thick line
    GTH = max(4, round(5 * K))       # halo line thickness (glow layer)
    layer = np.zeros((H, W, 3), np.uint8)
    glow_layer = np.zeros_like(layer)

    # Twinkling stars
    x, y, s, cz = project(STARS, R, camd)
    for i, (xi, yi, si) in enumerate(zip(x, y, s)):
        if 0 <= xi < W and 0 <= yi < H:
            tw = 0.55 + 0.45 * math.sin(t * 2.3 + i * 1.7)
            radius = max(1, int(1.0 * K * si / base))
            px, py = int(xi), int(yi)
            cv2.circle(layer, (px, py), radius, col(C_BRIGHT, tw), -1, cv2.LINE_AA)
            if radius >= 2:
                cv2.circle(layer, (px, py), 1, (255, 255, 235), -1, cv2.LINE_AA)

    # latitude rings (dim wire grid)
    for ring in LAT_RINGS:
        poly(layer, ring, R, camd, col(C_MID, 0.30), T1)

    # data-dot shell with scan wave
    shell = SHELL @ rot_y(t * 0.15).T
    x, y, s, z = project(shell, R, camd)
    wave = 0.5 + 0.5 * np.sin(shell[:, 1] * 4.0 - t * 2.2)
    front = np.clip(0.5 - z / 2.0, 0.0, 1.0)
    for xi, yi, fr, wv in zip(x.tolist(), y.tolist(), front.tolist(), wave.tolist()):
        b = (0.15 + 0.85 * fr) * (0.40 + 0.60 * wv)
        r = 2 if (wv > 0.92 and fr > 0.5) else 1
        c = col(mix(C_BRIGHT, C_WHITE, 0.6 if r == 2 else 0.2), b)
        cv2.circle(layer, (int(xi), int(yi)), max(1, int(r * K)), c, -1, cv2.LINE_AA)

    # Gyroscope outer rings: thin, glowing, spinning on different axes, with comets
    for rad, tx, tz, spin, cspeed, tail in GYROS:
        Rr = rot_y(spin * t) @ rot_x(tx) @ rot_z(tz)
        pts = (UNIT_CIRCLE * rad) @ Rr.T
        shaded_ring(layer, glow_layer, pts, R, camd, C_BRIGHT, T1, GTH, 0.30, 1.0,
                    t=t, speed=cspeed, tail=tail)

    # Equator tick ring (slightly tilted)
    tick_ring(layer, glow_layer, R, camd, 1.08, 120, t, rot_z(0.22), 0.10, C_BRIGHT, 0.2, 0.95)

    # Orbits with travelling light
    for i, (pts, sp) in enumerate(ORBITS):
        po = pts @ rot_y(t * 0.07 * (1 + i % 3)).T
        shaded_ring(layer, glow_layer, po, R, camd, C_MID, T1, 3, 0.15, 0.55,
                    t=t + i * 0.37, speed=sp, tail=0.14)

    # ---- centre energy beat modulated by hand collapse/expansion ----
    collapse = particle_system.collapse_factor if particle_system else 1.0
    beat = 0.5 + 0.5 * math.sin(t * (4.8 if collapse < 0.6 else 3.4))
    beat = beat ** 1.3
    pulse = (0.5 + 0.9 * beat) * max(0.35, collapse)
    core_k = (0.7 + 0.6 * beat) * collapse

    # core (spinning wireframe)
    Rc = rot_y(t * 0.6) @ rot_x(t * 0.35)
    for V, E, sc, th, bb in ((CORE_V, CORE_E, 0.20, T1, 0.85), (INNER_V, INNER_E, 0.11, T1, 0.6)):
        x, y, s, _ = project((V * sc * core_k) @ Rc.T, R, camd)
        for a, b2 in E:
            cv2.line(layer, (int(x[a]), int(y[a])), (int(x[b2]), int(y[b2])),
                     col(C_BRIGHT, bb), th, cv2.LINE_AA)
        for i in range(len(V)):
            cv2.circle(layer, (int(x[i]), int(y[i])), max(1, int(2.5 * K * s[i] / base)),
                       col((255, 255, 220)), -1, cv2.LINE_AA)

    cx, cy, cs, _ = project(np.zeros((1, 3)), R, camd)
    center = (int(cx[0]), int(cy[0]))
    crystal_r = max(4, int(0.15 * cs[0] * pulse * collapse))

    # Pulsing energy rings around the crystal
    for mult, b_, cc in ((2.8, 0.72, C_MID), (1.45, 0.92, C_BRIGHT)):
        rr = max(int(crystal_r * mult), 18 if mult > 2 else 10)
        cv2.circle(layer, center, rr, col(cc, b_ * pulse), max(1, T1), cv2.LINE_AA)
        cv2.circle(glow_layer, center, rr, col(cc, b_ * pulse), max(3, T2 * 2), cv2.LINE_AA)
    cv2.circle(glow_layer, center, int(crystal_r * (0.8 + 0.9 * beat)),
               col(C_BRIGHT, 0.12 + 0.30 * beat), -1, cv2.LINE_AA)

    # shockwave rings: expand from the centre and fade out
    for k in range(3):
        ph = (t * 0.8 + k / 3.0) % 1.0
        rr = int(crystal_r * (1.4 + ph * 6.0))
        bw = (1.0 - ph) ** 1.6
        cv2.circle(layer, center, rr, col(mix(C_BRIGHT, C_WHITE, 0.4), 0.9 * bw), 1, cv2.LINE_AA)
        cv2.circle(glow_layer, center, rr, col(C_BRIGHT, 0.9 * bw), max(3, T2 * 2), cv2.LINE_AA)

    crystal_rot = rot_y(t * 0.8) @ rot_x(t * 0.35)
    crystal_points = (CRYSTAL_V * (0.15 * pulse)) @ crystal_rot.T
    qx, qy, qs, qz = project(crystal_points, R, camd)
    face_layer = np.zeros_like(layer)
    face_order = sorted(range(len(CRYSTAL_F)),
                        key=lambda i: sum(qz[v] for v in CRYSTAL_F[i]), reverse=True)
    for face_i in face_order:
        face = CRYSTAL_F[face_i]
        pts = np.array([(int(qx[v]), int(qy[v])) for v in face], dtype=np.int32)
        shade = 0.24 if face_i % 2 == 0 else 0.14
        cv2.fillConvexPoly(face_layer, pts, col(C_BRIGHT, shade * pulse), cv2.LINE_AA)
    cv2.addWeighted(layer, 1.0, face_layer, 0.72, 0, dst=layer)
    for a, b2 in CRYSTAL_E:
        p1, p2 = (int(qx[a]), int(qy[a])), (int(qx[b2]), int(qy[b2]))
        cv2.line(layer, p1, p2, col(C_WHITE, 1.0 * pulse), max(1, round(K)), cv2.LINE_AA)
        cv2.line(glow_layer, p1, p2, col(C_BRIGHT, 1.0 * pulse), max(2, round(2 * K)), cv2.LINE_AA)
    highlight = (int(qx[0]), int(qy[0]))
    cv2.circle(layer, highlight, max(1, int(0.045 * crystal_r)), col((255, 255, 235)), -1, cv2.LINE_AA)

    nx, ny, ns, nz = project(NODES, R, camd)
    # glowing nodes
    for xi, yi, si, zi in zip(nx, ny, ns, nz):
        if -50 < xi < W + 50 and -50 < yi < H + 50:
            r = int(min(16, max(1, 1.35 * K * si / base)))
            front = 0.72 + 0.28 * (0.5 - zi / 2)
            px, py = int(xi), int(yi)
            cv2.circle(glow_layer, (px, py), r * 2, col(C_BRIGHT, front), -1, cv2.LINE_AA)
            cv2.circle(layer, (px, py), r, col(C_BRIGHT, front), -1, cv2.LINE_AA)
            cv2.circle(layer, (px, py), 1, (255, 255, 235), -1, cv2.LINE_AA)

    # Floating hologram words
    x, y, s, cz = project(LAB_POS, R, camd)
    for i in range(len(LAB_TXT)):
        xi, yi = x[i], y[i]
        if xi < -250 or xi > W + 250 or yi < -100 or yi > H + 100:
            continue
        fs = 0.22 * K * s[i] / base
        if fs < 0.14 or fs > 4:
            continue
        front = 0.5 - cz[i] / 2
        b = 0.45 + 0.55 * max(0.0, min(1.0, front))
        tw = 0.8 + 0.2 * math.sin(t * 3.0 + i * 1.3)       # each word shimmers slightly
        b *= tw
        th = 1 if fs < 1.2 else (2 if fs < 2.5 else 3)
        pos = (int(xi), int(yi))
        # big neon halo (glow layer) - 2 passes: thick + thin
        cv2.putText(glow_layer, LAB_TXT[i], pos, cv2.FONT_HERSHEY_SIMPLEX, fs,
                    col(C_BRIGHT, 1.25 * b), th + 4, cv2.LINE_AA)
        cv2.putText(glow_layer, LAB_TXT[i], pos, cv2.FONT_HERSHEY_SIMPLEX, fs,
                    col(C_BRIGHT, 1.4 * b), th + 1, cv2.LINE_AA)
        # bright white-hot core text
        cv2.putText(layer, LAB_TXT[i], pos, cv2.FONT_HERSHEY_SIMPLEX, fs,
                    col(mix(C_TEXT, C_WHITE, 0.55), min(1.4, b * 1.35)), th, cv2.LINE_AA)

    # Render interactive particle system
    if particle_system:
        particle_system.render(layer, glow_layer, R, camd, base, W, H, K, C_BRIGHT, C_MID)

    # Render fingertip beacons
    if telemetry and telemetry.fingertip_points:
        draw_fingertip_beacons(layer, glow_layer, telemetry.fingertip_points, center, K)

    # Holographic pointer for INDEX_POINT gesture (interpolated for 60 FPS glide)
    if telemetry and getattr(telemetry, "active_gesture", "") == "INDEX_POINT" and getattr(telemetry, "pointer_point", None):
        raw_px, raw_py = telemetry.pointer_point[0] * W, telemetry.pointer_point[1] * H
        if S.get("ptr_x") is None:
            S["ptr_x"], S["ptr_y"] = raw_px, raw_py
        else:
            S["ptr_x"] += (raw_px - S["ptr_x"]) * 0.45
            S["ptr_y"] += (raw_py - S["ptr_y"]) * 0.45
        px_pt = (int(S["ptr_x"]), int(S["ptr_y"]))
        r_ptr = max(8, int(12 * K))
        cv2.circle(glow_layer, px_pt, r_ptr + 2, col(C_BRIGHT, 1.1), max(2, int(2 * K)), cv2.LINE_AA)
        cv2.circle(layer, px_pt, r_ptr, C_WHITE, 1, cv2.LINE_AA)
        cv2.circle(layer, px_pt, max(2, int(3 * K)), C_BRIGHT, -1, cv2.LINE_AA)
    else:
        S["ptr_x"] = S["ptr_y"] = None

    # Pinch selection reticle
    if telemetry and getattr(telemetry, "active_gesture", "") == "PINCH" and getattr(telemetry, "pinch_point", None):
        pc_pt = (int(telemetry.pinch_point[0] * W), int(telemetry.pinch_point[1] * H))
        r_pin = max(6, int(10 * K))
        cv2.circle(glow_layer, pc_pt, r_pin + 3, (0, 215, 255), max(2, int(2 * K)), cv2.LINE_AA)
        cv2.circle(layer, pc_pt, r_pin, (255, 255, 255), 1, cv2.LINE_AA)

    # Special two-fingers focused beam
    if telemetry and telemetry.active_gesture == "TWO_FINGERS" and len(telemetry.fingertip_points) >= 2:
        p1 = (int(telemetry.fingertip_points[0][0] * W), int(telemetry.fingertip_points[0][1] * H))
        p2 = (int(telemetry.fingertip_points[1][0] * W), int(telemetry.fingertip_points[1][1] * H))
        cv2.line(glow_layer, p1, p2, col(C_BRIGHT, 1.4), max(3, int(3 * K)), cv2.LINE_AA)
        cv2.line(layer, p1, p2, (255, 255, 255), max(1, int(1.5 * K)), cv2.LINE_AA)

    # Special dual-palm resonance bridge
    if telemetry and telemetry.active_gesture == "DUAL_OPEN_PALMS" and len(telemetry.palm_points) >= 2:
        p1 = (int(telemetry.palm_points[0][0] * W), int(telemetry.palm_points[0][1] * H))
        p2 = (int(telemetry.palm_points[1][0] * W), int(telemetry.palm_points[1][1] * H))
        cv2.line(glow_layer, p1, p2, col(C_WHITE, 1.3), max(4, int(4 * K)), cv2.LINE_AA)
        cv2.line(layer, p1, p2, col(C_BRIGHT, 1.0), max(2, int(2 * K)), cv2.LINE_AA)
        mid = ((p1[0] + p2[0]) // 2, (p1[1] + p2[1]) // 2)
        cv2.circle(glow_layer, mid, int(45 * K), C_BRIGHT, max(3, int(3 * K)), cv2.LINE_AA)

    # HUD arcs around the sphere (state-reactive outer accent arc)
    draw_hud(layer, glow_layer, center, cs[0], t, zoom)
    st_cur = str(get_vision_state_info().get("state", "idle")).lower()
    if st_cur in ("processing", "searching", "generating", "thinking", "understanding"):
        r_act = int(max(30, cs[0] * 1.18))
        a_act = (t * 140) % 360
        cv2.ellipse(glow_layer, center, (r_act, r_act), 0, a_act, a_act + 80, C_VIOLET, max(2, int(2 * K)), cv2.LINE_AA)
        cv2.ellipse(layer, center, (r_act, r_act), 0, a_act, a_act + 80, C_WHITE, 1, cv2.LINE_AA)

    draw_title(layer, glow_layer, t)
    draw_status_panel(layer, glow_layer, t)

    # ---- fast 2-pass bloom on 1/4 resolution ----
    src = cv2.addWeighted(glow_layer, 1.0, layer, 0.42, 0)
    small = cv2.resize(src, (max(1, W // 4), max(1, H // 4)), interpolation=cv2.INTER_AREA)
    tight = cv2.GaussianBlur(small, (0, 0), max(0.8, 1.15 * K))
    wide = cv2.GaussianBlur(small, (0, 0), max(1.5, 4.2 * K))
    gk = GLOW[0]
    bloom = cv2.addWeighted(tight, 1.05 * gk, wide, 1.10 * gk, 0)
    glow = cv2.resize(bloom, (W, H), interpolation=cv2.INTER_LINEAR)
    out = cv2.addWeighted(layer, 1.15, glow, 0.62, 0)
    out = cv2.add(out, get_bg(RED_K[0]))
    return out


# ------------------------------------------------------------------ app state / UI
S = dict(
    yaw=0.0,
    pitch=0.15,
    roll=0.0,
    vyaw=AUTO_SPEED,
    vpitch=0.0,
    vroll=0.0,
    zoom=1.0,
    zoom_t=1.0,
    offset_x=0.0,
    offset_y=0.0,
    target_offset_x=0.0,
    target_offset_y=0.0,
    drag=False,
    lx=0,
    ly=0,
    mdx=0.0,
    mdy=0.0,
    show_camera=True,
    gesture_label="",
)


def clampz(z):
    return max(ZOOM_MIN, min(ZOOM_MAX, z))


def press(name):
    if name == "+":
        S["zoom_t"] = clampz(S["zoom_t"] * 1.25)
    elif name == "-":
        S["zoom_t"] = clampz(S["zoom_t"] / 1.25)
    else:
        S.update(
            yaw=0.0,
            pitch=0.15,
            roll=0.0,
            zoom_t=1.0,
            vyaw=AUTO_SPEED,
            vpitch=0.0,
            vroll=0.0,
            offset_x=0.0,
            offset_y=0.0,
            target_offset_x=0.0,
            target_offset_y=0.0,
        )


DATA_USER_QUERY = os.path.join(SCRIPT_DIR, "data", "user_query.json")
DATA_REQUESTS_DIR = os.path.join(SCRIPT_DIR, "data", "requests")
DATA_RESPONSES_DIR = os.path.join(SCRIPT_DIR, "data", "responses")
_QUERY_SEQ = 0

_INPUT_STATE = {
    "active": True,
    "text": "",
    "cursor_pos": 0,
    "sel_anchor": None,     # Optional[int] selection anchor
    "select_all": False,
    "clip_feedback": ("", 0.0),
    "cursor_visible": True,
    "last_blink": 0.0,
    "send_hover": False,
    "clear_hover": False,
    "stop_hover": False,
    "talk_hover": False,
    "bar_rect": None,       # (x, y, w, h)
    "slot_rect": None,      # (x1, y1, x2, y2)
    "line_layout": [],      # list of (line_start_idx, disp_start_idx, disp_str, y_base, text_x, fs)
    "send_rect": None,      # (x, y, w, h)
    "clear_rect": None,     # (x, y, w, h)
    "stop_rect": None,      # (x, y, w, h)
    "talk_rect": None,      # (x, y, w, h)
    "chat_history": [],     # list of (role, text, time)
    "last_recorded_reply": "",
    "last_recorded_req_id": "",
    "seen_response_ids": [],
}


def _clamp_cursor(pos: int) -> int:
    return max(0, min(pos, len(_INPUT_STATE["text"])))


def _get_selection_range():
    """Return (start, end) tuple if text is selected, else None."""
    if _INPUT_STATE.get("select_all") and _INPUT_STATE["text"]:
        return (0, len(_INPUT_STATE["text"]))
    anchor = _INPUT_STATE.get("sel_anchor")
    cur = _clamp_cursor(_INPUT_STATE.get("cursor_pos", 0))
    if anchor is not None and anchor != cur:
        a = _clamp_cursor(anchor)
        return (min(a, cur), max(a, cur))
    return None


def _clear_selection():
    _INPUT_STATE["sel_anchor"] = None
    _INPUT_STATE["select_all"] = False


def _delete_selection() -> bool:
    sel = _get_selection_range()
    if not sel:
        return False
    s, e = sel
    txt = _INPUT_STATE["text"]
    _INPUT_STATE["text"] = txt[:s] + txt[e:]
    _INPUT_STATE["cursor_pos"] = s
    _clear_selection()
    return True


def _insert_text_at_cursor(s: str):
    if not s:
        return
    _delete_selection()
    txt = _INPUT_STATE["text"]
    pos = _clamp_cursor(_INPUT_STATE.get("cursor_pos", len(txt)))
    _INPUT_STATE["text"] = txt[:pos] + s + txt[pos:]
    _INPUT_STATE["cursor_pos"] = pos + len(s)
    _INPUT_STATE["cursor_visible"] = True
    _INPUT_STATE["last_blink"] = time.time()


def _set_cursor(pos: int, extend_selection: bool = False):
    cur = _clamp_cursor(_INPUT_STATE.get("cursor_pos", 0))
    if extend_selection:
        if _INPUT_STATE.get("sel_anchor") is None:
            _INPUT_STATE["sel_anchor"] = cur
        _INPUT_STATE["select_all"] = False
    else:
        _clear_selection()
    _INPUT_STATE["cursor_pos"] = _clamp_cursor(pos)
    _INPUT_STATE["cursor_visible"] = True
    _INPUT_STATE["last_blink"] = time.time()


def _hit_test_cursor(click_x: int, click_y: int) -> int:
    """Map a mouse click (click_x, click_y) inside the input slot to a character index."""
    layout = _INPUT_STATE.get("line_layout") or []
    txt = _INPUT_STATE["text"]
    if not layout or not txt:
        return len(txt)

    # Pick closest line vertically
    best_line = min(layout, key=lambda item: abs(click_y - item[3]))
    _, disp_start_idx, disp_str, _, text_x, fs = best_line
    rel_x = click_x - text_x
    if rel_x <= 0:
        return disp_start_idx

    best_i = len(disp_str)
    best_dist = 10**9
    for i in range(len(disp_str) + 1):
        w = cv2.getTextSize(disp_str[:i], cv2.FONT_HERSHEY_SIMPLEX, fs, 1)[0][0] if i > 0 else 0
        d = abs(rel_x - w)
        if d < best_dist:
            best_dist = d
            best_i = i
    return _clamp_cursor(disp_start_idx + best_i)


def _clipboard_get() -> str:
    """Read UTF-8 text from the Windows clipboard safely."""
    if sys.platform == "win32":
        try:
            import win32clipboard
            import win32con
            win32clipboard.OpenClipboard()
            try:
                if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                    data = win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
                    return str(data or "")
            finally:
                win32clipboard.CloseClipboard()
        except Exception:
            pass
    try:
        import tkinter as tk
        r = tk.Tk()
        r.withdraw()
        txt = r.clipboard_get()
        r.destroy()
        return str(txt or "")
    except Exception:
        return ""


def _clipboard_set(text: str) -> bool:
    """Write UTF-8 text to the Windows clipboard safely."""
    if text is None:
        return False
    s = str(text)
    if sys.platform == "win32":
        try:
            import win32clipboard
            import win32con
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, s)
            finally:
                win32clipboard.CloseClipboard()
            return True
        except Exception:
            pass
    try:
        import tkinter as tk
        r = tk.Tk()
        r.withdraw()
        r.clipboard_clear()
        r.clipboard_append(s)
        r.update()
        r.destroy()
        return True
    except Exception:
        return False


def _hud_safe_text(s: str) -> str:
    """Convert Unicode text to an OpenCV-safe ASCII display string without altering stored UTF-8 text."""
    return "".join(ch if 32 <= ord(ch) <= 126 else "?" for ch in str(s or ""))


def _paste_into_input() -> bool:
    """Paste clipboard text into the HUD input bar cleanly at the cursor, preserving Unicode."""
    clip = _clipboard_get()
    if not clip:
        return False
    cleaned = clip.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = "".join(ch for ch in cleaned if ch == "\n" or (ord(ch) >= 32 and ch.isprintable()))
    if not cleaned:
        return False
    _insert_text_at_cursor(cleaned)
    _INPUT_STATE["clip_feedback"] = ("PASTED", time.time())
    return True


def _handle_input_key(key_ex: int, is_shift: bool = False) -> str:
    """
    Process a key press from cv2.waitKeyEx while the HUD input bar is active.
    Supports Left/Right/Home/End arrows, Shift+Arrow selection, Delete, Backspace,
    Ctrl+A/C/X/V, Enter/Shift+Enter, Esc, and printable ASCII.
    Returns 'exit' if Esc was pressed, else ''.
    """
    if key_ex < 0:
        return ""
    k = key_ex & 0xFF
    txt = _INPUT_STATE["text"]
    cur = _clamp_cursor(_INPUT_STATE.get("cursor_pos", len(txt)))

    # Extended Windows OpenCV waitKeyEx navigation keys
    if key_ex in (2424832, 0x250000, 65361):  # Left arrow
        _set_cursor(cur - 1, extend_selection=is_shift)
        return ""
    if key_ex in (2555904, 0x270000, 65363):  # Right arrow
        _set_cursor(cur + 1, extend_selection=is_shift)
        return ""
    if key_ex in (2359296, 0x240000, 65360):  # Home
        _set_cursor(0, extend_selection=is_shift)
        return ""
    if key_ex in (2293760, 0x230000, 65367):  # End
        _set_cursor(len(txt), extend_selection=is_shift)
        return ""
    if key_ex in (3014656, 0x2E0000, 65535):  # Delete key
        if not _delete_selection() and cur < len(txt):
            _INPUT_STATE["text"] = txt[:cur] + txt[cur + 1:]
        return ""

    if k == 1:  # Ctrl+A -> Select all
        if txt:
            _INPUT_STATE["sel_anchor"] = 0
            _INPUT_STATE["cursor_pos"] = len(txt)
            _INPUT_STATE["select_all"] = True
    elif k == 3:  # Ctrl+C -> Copy selected text (or full input / latest VISION reply)
        sel = _get_selection_range()
        if sel:
            src_txt = txt[sel[0]:sel[1]]
        else:
            src_txt = txt
        if not src_txt:
            for role, msg_txt, _ in reversed(_INPUT_STATE["chat_history"]):
                if role == "VISION" and msg_txt:
                    src_txt = msg_txt
                    break
        if src_txt and _clipboard_set(src_txt):
            _INPUT_STATE["clip_feedback"] = ("COPIED", time.time())
    elif k == 24:  # Ctrl+X -> Cut selected text (or full input)
        sel = _get_selection_range()
        cut_txt = txt[sel[0]:sel[1]] if sel else txt
        if cut_txt and _clipboard_set(cut_txt):
            if sel:
                _delete_selection()
            else:
                _INPUT_STATE["text"] = ""
                _INPUT_STATE["cursor_pos"] = 0
                _clear_selection()
            _INPUT_STATE["clip_feedback"] = ("CUT", time.time())
    elif k == 22:  # Ctrl+V -> Paste
        _paste_into_input()
    elif k in (10, 13):  # Enter / Numpad Enter
        if is_shift:
            _insert_text_at_cursor("\n")
        else:
            submit_text_input(_INPUT_STATE["text"])
            _clear_selection()
            _INPUT_STATE["cursor_pos"] = 0
    elif k == 8:  # Backspace
        if not _delete_selection() and cur > 0:
            _INPUT_STATE["text"] = txt[:cur - 1] + txt[cur:]
            _INPUT_STATE["cursor_pos"] = cur - 1
    elif k == 27:  # Esc
        dispatch_hud_action("__EXIT_VISION__")
        return "exit"
    elif 32 <= k <= 126:
        _insert_text_at_cursor(chr(k))
    elif 128 <= key_ex <= 0x10FFFF and (key_ex & 0xFFFF) != 0 and not (65360 <= key_ex <= 65535):
        ch = chr(key_ex)
        if ch.isprintable():
            _insert_text_at_cursor(ch)
    return ""


def _atomic_write_json(path: str, payload: dict):
    """Atomically write JSON via temp file + os.replace to prevent partial reads."""
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{path}.{os.getpid()}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f)
        f.flush()
    os.replace(tmp_path, path)


def dispatch_hud_action(action_code: str):
    """Publish a HUD action command (e.g. __ACTIVATE_VOICE__, __STOP__) atomically to the unified queue."""
    global _QUERY_SEQ
    _QUERY_SEQ += 1
    qid = f"{int(time.time() * 1000)}_{os.getpid()}_{_QUERY_SEQ:06d}_{action_code}"
    payload = {
        "query_id": qid,
        "text": action_code,
        "input_method": "button",
        "timestamp": time.time()
    }
    req_path = os.path.join(DATA_REQUESTS_DIR, f"{qid}.json")
    try:
        _atomic_write_json(req_path, payload)
    except Exception as e:
        try:
            _atomic_write_json(DATA_USER_QUERY, payload)
        except Exception as e2:
            print("[Interface] Action dispatch error:", e, e2)


def submit_text_input(query_text: str):
    """Atomically queue a typed text command in data/requests/ for reliable backend delivery."""
    global _QUERY_SEQ
    q = query_text.strip()
    if not q:
        _INPUT_STATE["clip_feedback"] = ("EMPTY", time.time())
        return
    _QUERY_SEQ += 1
    qid = f"{int(time.time() * 1000)}_{os.getpid()}_{_QUERY_SEQ:06d}"
    payload = {
        "query_id": qid,
        "text": q,
        "input_method": "text",
        "timestamp": time.time()
    }
    req_path = os.path.join(DATA_REQUESTS_DIR, f"{qid}.json")
    try:
        _atomic_write_json(req_path, payload)
        _INPUT_STATE["chat_history"].append(("YOU", q, time.time()))
        if len(_INPUT_STATE["chat_history"]) > 6:
            _INPUT_STATE["chat_history"].pop(0)
        _INPUT_STATE["text"] = ""
        _INPUT_STATE["cursor_pos"] = 0
        _clear_selection()
        _INPUT_STATE["clip_feedback"] = ("SENT", time.time())
    except Exception as e:
        print("[Interface] Query dispatch error:", e)
        _INPUT_STATE["chat_history"].append(("ERROR", f"Failed to send query: {e}", time.time()))
        if len(_INPUT_STATE["chat_history"]) > 6:
            _INPUT_STATE["chat_history"].pop(0)


def poll_hud_responses(responses_dir: Optional[str] = None, now: Optional[float] = None) -> int:
    """
    Consume all queued per-request response files in data/responses/ in chronological order
    so rapid sequential completions never lose intermediate HUD replies.
    Returns number of new replies appended to chat_history.
    """
    rdir = responses_dir or DATA_RESPONSES_DIR
    if not os.path.isdir(rdir):
        return 0
    ts_now = now if now is not None else time.time()
    added = 0
    try:
        files = sorted(f for f in os.listdir(rdir) if f.endswith(".json"))
    except Exception:
        return 0

    seen_ids = _INPUT_STATE.setdefault("seen_response_ids", [])
    for fname in files:
        fpath = os.path.join(rdir, fname)
        data = None
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            print("[Interface] Response read error:", e)
        try:
            os.remove(fpath)
        except Exception:
            pass

        if not isinstance(data, dict):
            continue
        reply_txt = str(data.get("result") or "").strip()
        req_id = str(data.get("request_id") or "")
        st = str(data.get("state") or "").lower()
        if not reply_txt:
            continue
        if req_id and req_id in seen_ids:
            continue

        if req_id:
            seen_ids.append(req_id)
            if len(seen_ids) > 128:
                seen_ids.pop(0)
            _INPUT_STATE["last_recorded_req_id"] = req_id
        _INPUT_STATE["last_recorded_reply"] = reply_txt
        role_label = "ERROR" if st == "error" else "VISION"
        _INPUT_STATE["chat_history"].append((role_label, reply_txt, ts_now))
        if len(_INPUT_STATE["chat_history"]) > 12:
            _INPUT_STATE["chat_history"].pop(0)
        added += 1
    return added


def _wrap_text_lines(text: str, max_px: int, font, font_scale: float, thickness: int = 1) -> list:
    """Wrap multi-line text into pixel-width-bounded lines for HUD rendering."""
    wrapped = []
    for para in str(text).splitlines() or [""]:
        para = para.strip()
        if not para:
            continue
        words = para.split(" ")
        cur = ""
        for w_tok in words:
            cand = f"{cur} {w_tok}".strip() if cur else w_tok
            tw, _ = cv2.getTextSize(cand, font, font_scale, thickness)[0]
            if tw <= max_px or not cur:
                cur = cand
            else:
                wrapped.append(cur)
                cur = w_tok
        if cur:
            wrapped.append(cur)
    return wrapped or [""]


def draw_chat_history_overlay(img, W, H, K):
    """Render floating holographic dialogue history above the input bar with multi-line wrapping."""
    history = _INPUT_STATE["chat_history"]
    if not history:
        return

    hist_w = int(min(W * 0.78, 920 * K))
    x0 = (W - hist_w) // 2
    is_multi = "\n" in _INPUT_STATE["text"]
    console_h = int(72 * K) if is_multi else int(54 * K)
    bar_top = H - console_h - int(44 * K)

    fs = 0.44 * K
    line_h = max(14, int(19 * K))
    pad_x = int(12 * K)
    max_lines_budget = max(4, min(16, (bar_top - int(80 * K)) // line_h))

    # Build wrapped entries from most recent turns within vertical budget
    rendered_entries = []
    total_lines = 0
    for role, text, _ in reversed(history[-4:]):
        prefix = f"[{role}]: "
        pw, _ = cv2.getTextSize(prefix, cv2.FONT_HERSHEY_SIMPLEX, fs, 1)[0]
        avail_px = max(120, hist_w - pad_x * 2 - pw)
        lines = _wrap_text_lines(text, avail_px, cv2.FONT_HERSHEY_SIMPLEX, fs, 1)
        remaining = max_lines_budget - total_lines
        if remaining <= 0:
            break
        if len(lines) > remaining:
            lines = lines[:remaining]
            if len(lines[-1]) > 3:
                lines[-1] = lines[-1][:-3] + "..."
        rendered_entries.append((role, prefix, pw, lines))
        total_lines += len(lines)
    rendered_entries.reverse()
    if not rendered_entries:
        return

    box_h = total_lines * line_h + int(14 * K)
    y0 = max(int(60 * K), bar_top - box_h - int(10 * K))
    r_hist = int(8 * K)
    _INPUT_STATE["chat_rect"] = (x0, y0, hist_w, box_h)

    # Translucent rounded glass backing
    overlay = img.copy()
    draw_rounded_rect(overlay, x0, y0, x0 + hist_w, y0 + box_h, (10, 15, 26), r_hist, -1)
    cv2.addWeighted(overlay, 0.78, img, 0.22, 0, img)
    draw_rounded_rect(img, x0, y0, x0 + hist_w, y0 + box_h, col(C_MID, 0.50), r_hist, 1)
    cv2.line(img, (x0 + r_hist, y0 + 1), (x0 + hist_w - r_hist, y0 + 1), col(C_BRIGHT, 0.45), 1)

    curr_y = y0 + int(17 * K)
    for role, prefix, pw, lines in rendered_entries:
        role_col = C_BRIGHT if role == "YOU" else ((70, 85, 255) if role == "ERROR" else C_WHITE)
        base_text_col = col(C_TEXT if role == "YOU" else C_WHITE, 0.92)
        for idx, line in enumerate(lines):
            if idx == 0:
                cv2.putText(img, prefix, (x0 + pad_x, curr_y),
                            cv2.FONT_HERSHEY_SIMPLEX, fs, col(role_col, 0.95), 1, cv2.LINE_AA)
            l_col = col(C_BRIGHT, 0.95) if (line.startswith("Sources:") or line.startswith("[1]") or line.startswith("[2]") or line.startswith("[3]")) else base_text_col
            cv2.putText(img, _hud_safe_text(line), (x0 + pad_x + pw, curr_y),
                        cv2.FONT_HERSHEY_SIMPLEX, fs, l_col, 1, cv2.LINE_AA)
            curr_y += line_h


def draw_rounded_rect(img, x1, y1, x2, y2, color, radius=8, thickness=-1):
    """Draws an anti-aliased smooth rounded rectangle (filled or outlined) on an OpenCV image."""
    r = int(max(1, min(radius, (x2 - x1) // 2, (y2 - y1) // 2)))
    if thickness == -1:
        # Filled rounded rectangle
        cv2.rectangle(img, (x1 + r, y1), (x2 - r, y2), color, -1)
        cv2.rectangle(img, (x1, y1 + r), (x2, y2 - r), color, -1)
        cv2.circle(img, (x1 + r, y1 + r), r, color, -1, cv2.LINE_AA)
        cv2.circle(img, (x2 - r, y1 + r), r, color, -1, cv2.LINE_AA)
        cv2.circle(img, (x1 + r, y2 - r), r, color, -1, cv2.LINE_AA)
        cv2.circle(img, (x2 - r, y2 - r), r, color, -1, cv2.LINE_AA)
    else:
        # Outlined rounded rectangle
        cv2.line(img, (x1 + r, y1), (x2 - r, y1), color, thickness, cv2.LINE_AA)
        cv2.line(img, (x1 + r, y2), (x2 - r, y2), color, thickness, cv2.LINE_AA)
        cv2.line(img, (x1, y1 + r), (x1, y2 - r), color, thickness, cv2.LINE_AA)
        cv2.line(img, (x2, y1 + r), (x2, y2 - r), color, thickness, cv2.LINE_AA)
        cv2.ellipse(img, (x1 + r, y1 + r), (r, r), 180, 0, 90, color, thickness, cv2.LINE_AA)
        cv2.ellipse(img, (x2 - r, y1 + r), (r, r), 270, 0, 90, color, thickness, cv2.LINE_AA)
        cv2.ellipse(img, (x2 - r, y2 - r), (r, r), 0, 0, 90, color, thickness, cv2.LINE_AA)
        cv2.ellipse(img, (x1 + r, y2 - r), (r, r), 90, 0, 90, color, thickness, cv2.LINE_AA)


def draw_holographic_input_bar(img, W, H, K, now):
    """
    Render premium, elevated cyberpunk AI command console.
    Features frosted obsidian glass, rounded corners, inset slot, animated audio equalizer,
    live mic status pills, multiline input, and tactile quick-action buttons ([TALK], [STOP], [CLR], [SEND]).
    """
    is_multiline = "\n" in _INPUT_STATE["text"]
    bar_w = int(min(W * 0.90, 1080 * K))
    bar_h = int(72 * K) if is_multiline else int(54 * K)
    x0 = (W - bar_w) // 2
    y0 = H - bar_h - int(16 * K)
    r_panel = int(10 * K)

    _INPUT_STATE["bar_rect"] = (x0, y0, bar_w, bar_h)

    # Action Button dimensions
    btn_w = int(66 * K)
    btn_h = int(34 * K)
    btn_y = y0 + (bar_h - btn_h) // 2
    btn_r = int(6 * K)

    send_x = x0 + bar_w - btn_w - int(10 * K)
    clr_x = send_x - int(58 * K) - int(6 * K)
    stop_x = clr_x - btn_w - int(6 * K)
    talk_x = stop_x - btn_w - int(6 * K)

    _INPUT_STATE["send_rect"] = (send_x, btn_y, btn_w, btn_h)
    _INPUT_STATE["clear_rect"] = (clr_x, btn_y, int(58 * K), btn_h)
    _INPUT_STATE["stop_rect"] = (stop_x, btn_y, btn_w, btn_h)
    _INPUT_STATE["talk_rect"] = (talk_x, btn_y, btn_w, btn_h)

    # 1. Subtle Outer Glow Halo & Console Body (ROI-scoped to avoid full-frame copy overhead)
    pulse = 0.55 + 0.45 * math.sin(now * 3.4)
    glow_expand = int(5 * K)
    glow_col = col(C_BRIGHT, 0.20 * pulse) if _INPUT_STATE["active"] else col(C_MID, 0.09 * pulse)
    rx1, ry1 = max(0, x0 - glow_expand), max(0, y0 - glow_expand)
    rx2, ry2 = min(W, x0 + bar_w + glow_expand), min(H, y0 + bar_h + glow_expand)
    roi = img[ry1:ry2, rx1:rx2]
    overlay = roi.copy()
    draw_rounded_rect(overlay, x0 - rx1 - glow_expand, y0 - ry1 - glow_expand,
                      x0 - rx1 + bar_w + glow_expand, y0 - ry1 + bar_h + glow_expand, glow_col, r_panel + glow_expand, -1)

    # 2. Elevated Glassmorphic Deep Obsidian Console Body
    body_col = (18, 24, 38) if _INPUT_STATE["active"] else (12, 16, 26)
    draw_rounded_rect(overlay, x0 - rx1, y0 - ry1, x0 - rx1 + bar_w, y0 - ry1 + bar_h, body_col, r_panel, -1)

    # 3. Top Cyber Light Rail
    top_rail_col = col(C_BRIGHT, 0.65 if _INPUT_STATE["active"] else 0.35)
    cv2.line(overlay, (x0 - rx1 + r_panel + int(6 * K), y0 - ry1 + 1),
             (x0 - rx1 + bar_w - r_panel - int(6 * K), y0 - ry1 + 1), top_rail_col, 1)

    cv2.addWeighted(overlay, 0.82, roi, 0.18, 0, roi)

    # 4. Precision Rounded Tech Borders
    border_main = col(C_BRIGHT, 0.95 if _INPUT_STATE["active"] else 0.70)
    border_inner = col(C_MID, 0.45 if _INPUT_STATE["active"] else 0.25)
    draw_rounded_rect(img, x0, y0, x0 + bar_w, y0 + bar_h, border_main, r_panel, 1)
    draw_rounded_rect(img, x0 + 2, y0 + 2, x0 + bar_w - 2, y0 + bar_h - 2, border_inner, r_panel - 2, 1)

    # 5. Upper Status Header & Animated Telemetry Rail
    st_info = get_vision_state_info()
    mic_raw = str(st_info.get("mic_state", "")).upper()
    state_raw = str(st_info.get("state", "")).lower()
    hud_raw = str(st_info.get("hud_status", "")).upper()
    tts_raw = str(st_info.get("tts_state", "")).upper()
    tts_err = str(st_info.get("tts_error", "")).strip()

    # Determine Live State Pill & Colors
    if state_raw == "mic_error" or "MIC ERROR" in mic_raw:
        pill_dot = (40, 40, 245)
        pill_text = "● MIC ERROR"
        pill_border = (60, 60, 255)
        eq_active = False
    elif state_raw == "error" or hud_raw in ("ERROR", "SEARCH ERROR"):
        pill_dot = (40, 40, 245)
        pill_text = f"● {hud_raw or 'ERROR'}"
        pill_border = (60, 60, 255)
        eq_active = False
    elif state_raw == "searching" or hud_raw in ("SEARCHING", "RETRIEVING RESULTS", "READING SOURCES", "ANALYZING INFORMATION"):
        pill_dot = (0, 215, 255)
        pill_text = f"✦ {hud_raw or 'SEARCHING'}..."
        pill_border = (0, 190, 230)
        eq_active = False
    elif "TTS INITIALIZING" in tts_raw:
        pill_dot = (0, 215, 255)
        pill_text = "✦ TTS INITIALIZING..."
        pill_border = (0, 190, 230)
        eq_active = False
    elif "GENERATING SPEECH" in tts_raw:
        pill_dot = (0, 215, 255)
        pill_text = "✦ GENERATING SPEECH..."
        pill_border = (0, 190, 230)
        eq_active = False
    elif "MIC INITIALIZING" in mic_raw:
        pill_dot = (0, 215, 255)
        pill_text = "✦ MIC INITIALIZING..."
        pill_border = (0, 190, 230)
        eq_active = False
    elif state_raw == "generating" or hud_raw == "GENERATING RESPONSE":
        pill_dot = (0, 215, 255)
        pill_text = "✦ GENERATING RESPONSE..."
        pill_border = (0, 190, 230)
        eq_active = False
    elif state_raw == "speaking" or "SPEAK" in mic_raw or tts_raw == "SPEAKING":
        pill_dot = (40, 40, 245)
        pill_text = "● VISION SPEAKING"
        pill_border = (60, 60, 255)
        eq_active = False
    elif "SPEECH DETECTED" in mic_raw or state_raw == "speech_detected":
        pill_dot = (0, 255, 200)
        pill_text = "● SPEECH DETECTED"
        pill_border = (0, 220, 180)
        eq_active = True
    elif "TRANSCRIB" in mic_raw or state_raw == "transcribing":
        pill_dot = (255, 180, 50)
        pill_text = "● TRANSCRIBING AUDIO"
        pill_border = (240, 160, 40)
        eq_active = True
    elif "TRANSCRIPTION COMPLETE" in mic_raw or state_raw == "transcription_complete":
        pill_dot = (0, 230, 140)
        pill_text = "● TRANSCRIPTION COMPLETE"
        pill_border = (0, 200, 120)
        eq_active = False
    elif "PAUSE" in mic_raw or state_raw in ("processing", "thinking") or hud_raw == "PROCESSING":
        pill_dot = (0, 215, 255)
        pill_text = "✦ PROCESSING..."
        pill_border = (0, 190, 230)
        eq_active = False
    elif state_raw in ("response_ready", "executing") or hud_raw == "RESPONSE READY":
        pill_dot = (0, 230, 140)
        pill_text = "● RESPONSE READY" + (" (TTS WARN)" if tts_err else "")
        pill_border = (0, 200, 120)
        eq_active = False
    elif "LISTEN" in mic_raw or "MIC ACTIVE" in mic_raw or state_raw == "listening":
        pill_dot = col(C_BRIGHT, 0.70 + 0.30 * pulse)
        pill_text = "● MIC ACTIVE"
        pill_border = col(C_BRIGHT, 0.85)
        eq_active = True
    elif "CLAP" in mic_raw or state_raw == "monitoring":
        pill_dot = col(C_MID, 0.85)
        pill_text = "○ CLAP & WAKE-WORD ACTIVE"
        pill_border = col(C_MID, 0.65)
        eq_active = False
    elif "INTERRUPT" in mic_raw or state_raw == "interrupted":
        pill_dot = (0, 140, 255)
        pill_text = "■ STOPPED"
        pill_border = (0, 120, 220)
        eq_active = False
    else:
        pill_dot = col(C_MID, 0.65)
        pill_text = "○ MIC STANDBY"
        pill_border = col(C_MID, 0.45)
        eq_active = False

    pill_fs = 0.32 * K
    pill_tw, _ = cv2.getTextSize(pill_text, cv2.FONT_HERSHEY_SIMPLEX, pill_fs, 1)[0]
    pill_w = pill_tw + int(24 * K)
    pill_h = int(16 * K)
    pill_x = x0 + int(8 * K)
    pill_y = y0 - pill_h - int(5 * K)

    # Draw Status Pill with rounded corners
    draw_rounded_rect(img, pill_x, pill_y, pill_x + pill_w, pill_y + pill_h, pill_border, int(4 * K), 1)
    cv2.putText(img, pill_text, (pill_x + int(8 * K), pill_y + int(12 * K)),
                cv2.FONT_HERSHEY_SIMPLEX, pill_fs, pill_dot, 1, cv2.LINE_AA)

    # Animated Mini Equalizer Bars (||||) when listening or transcribing
    if eq_active:
        eq_x = pill_x + pill_w + int(8 * K)
        eq_y_mid = pill_y + pill_h // 2
        for bar_idx in range(4):
            bar_amp = int((4 + 3 * math.sin(now * 8.0 + bar_idx * 1.5)) * K)
            bx = eq_x + int(bar_idx * 5 * K)
            cv2.line(img, (bx, eq_y_mid - bar_amp), (bx, eq_y_mid + bar_amp), col(C_BRIGHT, 0.9), 1, cv2.LINE_AA)

    # Right side of status rail: Protocol / Shortcuts + Clipboard Feedback
    fb_lbl, fb_t = _INPUT_STATE.get("clip_feedback", ("", 0.0))
    if fb_lbl and (now - fb_t) < 1.4:
        hints = f"[{fb_lbl}]  |  CTRL+C/V: COPY/PASTE  |  ENTER: SEND"
    else:
        hints = "CTRL+C/V: COPY/PASTE  |  SHIFT+ENTER: NEWLINE  |  ENTER: SEND"
    hint_fs = 0.30 * K
    ht_w, _ = cv2.getTextSize(hints, cv2.FONT_HERSHEY_SIMPLEX, hint_fs, 1)[0]
    cv2.putText(img, hints, (x0 + bar_w - ht_w - int(6 * K), y0 - int(5 * K)),
                cv2.FONT_HERSHEY_SIMPLEX, hint_fs, col(C_MID, 0.65), 1, cv2.LINE_AA)

    # 6. Recessed Dark Input Slot (Distinct Inset Field)
    slot_x1 = x0 + int(10 * K)
    slot_y1 = y0 + int(7 * K)
    slot_x2 = talk_x - int(10 * K)
    slot_y2 = y0 + bar_h - int(7 * K)
    slot_r = int(6 * K)
    _INPUT_STATE["slot_rect"] = (slot_x1, slot_y1, slot_x2, slot_y2)

    slot_roi = img[slot_y1:slot_y2, slot_x1:slot_x2]
    slot_overlay = slot_roi.copy()
    slot_bg = (10, 14, 22) if not _INPUT_STATE["active"] else (14, 18, 30)
    draw_rounded_rect(slot_overlay, 0, 0, slot_x2 - slot_x1, slot_y2 - slot_y1, slot_bg, slot_r, -1)
    cv2.addWeighted(slot_overlay, 0.85, slot_roi, 0.15, 0, slot_roi)

    slot_border = col(C_BRIGHT, 0.80) if _INPUT_STATE["active"] else col(C_MID, 0.40)
    draw_rounded_rect(img, slot_x1, slot_y1, slot_x2, slot_y2, slot_border, slot_r, 1)

    # 7. Holographic Prompt Terminal Glyph
    prefix = ">> "
    fs = 0.46 * K
    line_h = int(22 * K)
    first_line_y = slot_y1 + int(24 * K) if not is_multiline else slot_y1 + int(20 * K)
    cv2.putText(img, prefix, (slot_x1 + int(10 * K), first_line_y),
                cv2.FONT_HERSHEY_SIMPLEX, fs, col(C_BRIGHT, 1.0), 1, cv2.LINE_AA)
    pw, _ = cv2.getTextSize(prefix, cv2.FONT_HERSHEY_SIMPLEX, fs, 1)[0]
    text_x = slot_x1 + int(10 * K) + pw
    max_text_w = slot_x2 - text_x - int(10 * K)

    # 8. User Input String (with cursor positioning, selection highlight, and multiline support)
    raw_text = _INPUT_STATE["text"]
    cur_pos = _clamp_cursor(_INPUT_STATE.get("cursor_pos", len(raw_text)))
    sel_range = _get_selection_range()
    _INPUT_STATE["line_layout"] = []

    if raw_text:
        lines = raw_text.split("\n")
        # Compute character offsets for each line
        line_spans = []
        offset = 0
        for ln in lines:
            line_spans.append((offset, offset + len(ln), ln))
            offset += len(ln) + 1

        # Pick visible slice of lines containing cursor_pos
        cur_line_idx = 0
        for li, (ls, le, _) in enumerate(line_spans):
            if ls <= cur_pos <= le:
                cur_line_idx = li
                break

        max_vis = 2 if is_multiline else 1
        start_li = max(0, min(cur_line_idx - max_vis + 1, len(line_spans) - max_vis))
        visible_spans = line_spans[start_li:start_li + max_vis]

        if _INPUT_STATE["active"] and now - _INPUT_STATE["last_blink"] > 0.42:
            _INPUT_STATE["cursor_visible"] = not _INPUT_STATE["cursor_visible"]
            _INPUT_STATE["last_blink"] = now

        for idx, (ls, le, line_str) in enumerate(visible_spans):
            curr_y = first_line_y + idx * line_h
            disp_start = 0
            disp_end = len(line_str)

            # Keep cursor inside visible horizontal window
            if ls <= cur_pos <= le:
                rel_cur = cur_pos - ls
                while rel_cur > disp_start and cv2.getTextSize(line_str[disp_start:rel_cur], cv2.FONT_HERSHEY_SIMPLEX, fs, 1)[0][0] > max_text_w:
                    disp_start += 1
            disp = line_str[disp_start:disp_end]
            while len(disp) > 1 and cv2.getTextSize(disp, cv2.FONT_HERSHEY_SIMPLEX, fs, 1)[0][0] > max_text_w:
                disp_end -= 1
                disp = line_str[disp_start:disp_end]

            _INPUT_STATE["line_layout"].append((ls, ls + disp_start, disp, curr_y, text_x, fs))

            # Draw selection highlight if overlapping this visible line
            if sel_range is not None:
                s0 = max(sel_range[0], ls + disp_start)
                s1 = min(sel_range[1], ls + disp_start + len(disp))
                if s1 > s0:
                    pre_w = cv2.getTextSize(disp[:s0 - (ls + disp_start)], cv2.FONT_HERSHEY_SIMPLEX, fs, 1)[0][0] if s0 > (ls + disp_start) else 0
                    sel_w = cv2.getTextSize(disp[s0 - (ls + disp_start):s1 - (ls + disp_start)], cv2.FONT_HERSHEY_SIMPLEX, fs, 1)[0][0]
                    cv2.rectangle(img, (text_x + pre_w, curr_y - int(14 * K)), (text_x + pre_w + sel_w, curr_y + int(4 * K)), (65, 95, 145), -1)

            cv2.putText(img, _hud_safe_text(disp), (text_x, curr_y),
                        cv2.FONT_HERSHEY_SIMPLEX, fs, col(C_WHITE, 1.0), 1, cv2.LINE_AA)

            # Blinking Neon Cursor at actual cursor_pos
            if _INPUT_STATE["active"] and ls <= cur_pos <= le and _INPUT_STATE["cursor_visible"]:
                rel = max(0, min(cur_pos - (ls + disp_start), len(disp)))
                cw = cv2.getTextSize(disp[:rel], cv2.FONT_HERSHEY_SIMPLEX, fs, 1)[0][0] if rel > 0 else 0
                cur_x = text_x + cw + 1
                cv2.line(img, (cur_x, curr_y - int(14 * K)), (cur_x, curr_y + int(4 * K)),
                         col(C_BRIGHT, 1.0), 2, cv2.LINE_AA)
                cv2.circle(img, (cur_x, curr_y - int(14 * K)), 1, col(C_WHITE, 1.0), -1)
    else:
        placeholder = "Ask VISION anything or type a command..."
        if _INPUT_STATE["active"]:
            placeholder = "Type message or command... (Enter to send, Shift+Enter for new line)"
        cv2.putText(img, placeholder, (text_x, first_line_y),
                    cv2.FONT_HERSHEY_SIMPLEX, fs * 0.88, col(C_MID, 0.70), 1, cv2.LINE_AA)
        if _INPUT_STATE["active"]:
            if now - _INPUT_STATE["last_blink"] > 0.42:
                _INPUT_STATE["cursor_visible"] = not _INPUT_STATE["cursor_visible"]
                _INPUT_STATE["last_blink"] = now
            if _INPUT_STATE["cursor_visible"]:
                cv2.line(img, (text_x, first_line_y - int(14 * K)), (text_x, first_line_y + int(4 * K)),
                         col(C_BRIGHT, 1.0), 2, cv2.LINE_AA)

    # 9. Tactile Action Buttons with Rounded Corners & Glow
    btn_fs = 0.38 * K
    text_y_offset = int(22 * K)

    # Button 1: [🎙 TALK] (Push to Talk / Activate Voice)
    talk_hover = _INPUT_STATE.get("talk_hover", False)
    is_listening = "LISTEN" in mic_raw or state_raw == "listening"
    talk_bg = img.copy()
    if is_listening:
        draw_rounded_rect(talk_bg, talk_x, btn_y, talk_x + btn_w, btn_y + btn_h, (35, 80, 50), btn_r, -1)
        cv2.addWeighted(talk_bg, 0.80, img, 0.20, 0, img)
        draw_rounded_rect(img, talk_x, btn_y, talk_x + btn_w, btn_y + btn_h, col(C_BRIGHT, 1.0), btn_r, 2)
        talk_tcol = col(C_WHITE, 1.0)
    elif talk_hover:
        draw_rounded_rect(talk_bg, talk_x, btn_y, talk_x + btn_w, btn_y + btn_h, (40, 70, 80), btn_r, -1)
        cv2.addWeighted(talk_bg, 0.80, img, 0.20, 0, img)
        draw_rounded_rect(img, talk_x, btn_y, talk_x + btn_w, btn_y + btn_h, col(C_BRIGHT, 1.0), btn_r, 1)
        talk_tcol = col(C_WHITE, 1.0)
    else:
        draw_rounded_rect(talk_bg, talk_x, btn_y, talk_x + btn_w, btn_y + btn_h, (20, 28, 38), btn_r, -1)
        cv2.addWeighted(talk_bg, 0.70, img, 0.30, 0, img)
        draw_rounded_rect(img, talk_x, btn_y, talk_x + btn_w, btn_y + btn_h, col(C_MID, 0.60), btn_r, 1)
        talk_tcol = col(C_TEXT, 0.85)

    talk_lbl = "TALK"
    tl_w, _ = cv2.getTextSize(talk_lbl, cv2.FONT_HERSHEY_SIMPLEX, btn_fs, 1)[0]
    cv2.putText(img, talk_lbl, (talk_x + (btn_w - tl_w) // 2, btn_y + text_y_offset),
                cv2.FONT_HERSHEY_SIMPLEX, btn_fs, talk_tcol, 1, cv2.LINE_AA)

    # Button 2: [■ STOP] (Instant Barge-In / Interrupt)
    stop_hover = _INPUT_STATE.get("stop_hover", False)
    is_active_speaking = state_raw == "speaking" or "SPEAK" in mic_raw
    stop_bg = img.copy()
    if is_active_speaking or stop_hover:
        draw_rounded_rect(stop_bg, stop_x, btn_y, stop_x + btn_w, btn_y + btn_h, (25, 25, 105), btn_r, -1)
        cv2.addWeighted(stop_bg, 0.85, img, 0.15, 0, img)
        draw_rounded_rect(img, stop_x, btn_y, stop_x + btn_w, btn_y + btn_h, (50, 50, 255), btn_r, 2 if is_active_speaking else 1)
        stop_tcol = col(C_WHITE, 1.0)
    else:
        draw_rounded_rect(stop_bg, stop_x, btn_y, stop_x + btn_w, btn_y + btn_h, (25, 20, 30), btn_r, -1)
        cv2.addWeighted(stop_bg, 0.70, img, 0.30, 0, img)
        draw_rounded_rect(img, stop_x, btn_y, stop_x + btn_w, btn_y + btn_h, (50, 40, 90), btn_r, 1)
        stop_tcol = (90, 80, 160)

    stop_lbl = "STOP"
    stl_w, _ = cv2.getTextSize(stop_lbl, cv2.FONT_HERSHEY_SIMPLEX, btn_fs, 1)[0]
    cv2.putText(img, stop_lbl, (stop_x + (btn_w - stl_w) // 2, btn_y + text_y_offset),
                cv2.FONT_HERSHEY_SIMPLEX, btn_fs, stop_tcol, 1, cv2.LINE_AA)

    # Button 3: [✕ CLR] (Clear Input Text)
    clr_hover = _INPUT_STATE.get("clear_hover", False)
    clr_w = int(58 * K)
    clr_bg = img.copy()
    if clr_hover:
        draw_rounded_rect(clr_bg, clr_x, btn_y, clr_x + clr_w, btn_y + btn_h, (45, 45, 85), btn_r, -1)
        cv2.addWeighted(clr_bg, 0.75, img, 0.25, 0, img)
        draw_rounded_rect(img, clr_x, btn_y, clr_x + clr_w, btn_y + btn_h, col((120, 150, 255), 1.0), btn_r, 1)
        clr_tcol = col(C_WHITE, 1.0)
    else:
        draw_rounded_rect(clr_bg, clr_x, btn_y, clr_x + clr_w, btn_y + btn_h, (20, 24, 34), btn_r, -1)
        cv2.addWeighted(clr_bg, 0.70, img, 0.30, 0, img)
        draw_rounded_rect(img, clr_x, btn_y, clr_x + clr_w, btn_y + btn_h, col(C_MID, 0.50), btn_r, 1)
        clr_tcol = col(C_TEXT, 0.75)

    clr_lbl = "CLR"
    cl_w, _ = cv2.getTextSize(clr_lbl, cv2.FONT_HERSHEY_SIMPLEX, btn_fs, 1)[0]
    cv2.putText(img, clr_lbl, (clr_x + (clr_w - cl_w) // 2, btn_y + text_y_offset),
                cv2.FONT_HERSHEY_SIMPLEX, btn_fs, clr_tcol, 1, cv2.LINE_AA)

    # Button 4: [► SEND] (Execute Command)
    send_hover = _INPUT_STATE.get("send_hover", False)
    send_bg = img.copy()
    if send_hover:
        draw_rounded_rect(send_bg, send_x, btn_y, send_x + btn_w, btn_y + btn_h, (110, 85, 25), btn_r, -1)
        cv2.addWeighted(send_bg, 0.85, img, 0.15, 0, img)
        draw_rounded_rect(img, send_x, btn_y, send_x + btn_w, btn_y + btn_h, col(C_BRIGHT, 1.0), btn_r, 2)
        send_tcol = col(C_WHITE, 1.0)
    else:
        draw_rounded_rect(send_bg, send_x, btn_y, send_x + btn_w, btn_y + btn_h, (65, 50, 18) if _INPUT_STATE["active"] else (22, 28, 38), btn_r, -1)
        cv2.addWeighted(send_bg, 0.75, img, 0.25, 0, img)
        draw_rounded_rect(img, send_x, btn_y, send_x + btn_w, btn_y + btn_h, col(C_BRIGHT, 0.85 if _INPUT_STATE["active"] else 0.60), btn_r, 1)
        send_tcol = col(C_BRIGHT, 1.0 if _INPUT_STATE["active"] else 0.85)

    send_lbl = "SEND"
    sl_w, _ = cv2.getTextSize(send_lbl, cv2.FONT_HERSHEY_SIMPLEX, btn_fs, 1)[0]
    cv2.putText(img, send_lbl, (send_x + (btn_w - sl_w) // 2, btn_y + text_y_offset),
                cv2.FONT_HERSHEY_SIMPLEX, btn_fs, send_tcol, 1, cv2.LINE_AA)


def on_mouse(ev, x, y, flags, _):
    # Check input bar and button interactions
    if _INPUT_STATE.get("bar_rect") and _INPUT_STATE.get("send_rect") and _INPUT_STATE.get("clear_rect"):
        sx, sy, sw, sh = _INPUT_STATE["send_rect"]
        cx, cy, cw, ch = _INPUT_STATE["clear_rect"]
        stx, sty, stw, sth = _INPUT_STATE["stop_rect"]
        tkx, tky, tkw, tkh = _INPUT_STATE["talk_rect"]
        bx, by, bw, bh = _INPUT_STATE["bar_rect"]

        _INPUT_STATE["send_hover"] = (sx <= x <= sx + sw and sy <= y <= sy + sh)
        _INPUT_STATE["clear_hover"] = (cx <= x <= cx + cw and cy <= y <= cy + ch)
        _INPUT_STATE["stop_hover"] = (stx <= x <= stx + stw and sty <= y <= sty + sth)
        _INPUT_STATE["talk_hover"] = (tkx <= x <= tkx + tkw and tky <= y <= tky + tkh)

        if ev == cv2.EVENT_RBUTTONDOWN:
            if bx <= x <= bx + bw and by <= y <= by + bh:
                _INPUT_STATE["active"] = True
                _paste_into_input()
                return

        if ev == cv2.EVENT_LBUTTONDOWN:
            if _INPUT_STATE["send_hover"]:
                submit_text_input(_INPUT_STATE["text"])
                _INPUT_STATE["select_all"] = False
                return
            elif _INPUT_STATE["clear_hover"]:
                _INPUT_STATE["text"] = ""
                _INPUT_STATE["cursor_pos"] = 0
                _clear_selection()
                return
            elif _INPUT_STATE["stop_hover"]:
                try:
                    flag_p = os.path.join(tempfile.gettempdir(), "vision_interrupt.flag")
                    with open(flag_p, "w", encoding="utf-8") as ff:
                        ff.write("1")
                except Exception:
                    pass
                dispatch_hud_action("__STOP__")
                return
            elif _INPUT_STATE["talk_hover"]:
                dispatch_hud_action("__ACTIVATE_VOICE__")
                return
            elif bx <= x <= bx + bw and by <= y <= by + bh:
                _INPUT_STATE["active"] = True
                _set_cursor(_hit_test_cursor(x, y))
                return
            else:
                _INPUT_STATE["active"] = False

    if ev == cv2.EVENT_LBUTTONDOWN:
        S["drag"], S["lx"], S["ly"] = True, x, y
    elif ev == cv2.EVENT_MOUSEMOVE and S["drag"]:
        S["mdx"] += (x - S["lx"]) / W
        S["mdy"] += (y - S["ly"]) / W
        S["lx"], S["ly"] = x, y
    elif ev == cv2.EVENT_LBUTTONUP:
        S["drag"] = False
    elif ev == cv2.EVENT_MOUSEWHEEL:
        S["zoom_t"] = clampz(S["zoom_t"] * (1.1 if flags > 0 else 1 / 1.1))


def draw_scanline(img, t):
    """Transparent beam with a soft halo, moving smoothly up and down."""
    span = max(1, H - 1)
    phase = (t * 190) % (2 * span)
    y_float = phase if phase <= span else 2 * span - phase
    y = int(y_float)
    frac = y_float - y
    tint = np.empty((1, W, 3), dtype=np.uint8)
    tint[:] = C_BRIGHT
    for offset, alpha in ((-3, 0.035), (-2, 0.07), (-1, 0.16),
                          (0, 0.68), (1, 0.16), (2, 0.07), (3, 0.035)):
        for yy, weight in ((y + offset, 1.0 - frac), (y + offset + 1, frac)):
            if 0 <= yy < H and weight > 0.001:
                row = img[yy:yy + 1]
                a = alpha * weight
                img[yy:yy + 1] = cv2.addWeighted(row, 1.0 - a, tint, a, 0)


def sync_render_size():
    """Match the render canvas to the resizable window (capped to save power)."""
    global W, H, K, F
    try:
        _, _, view_w, view_h = cv2.getWindowImageRect(WIN)
    except cv2.error:
        return
    if view_w < 320 or view_h < 240:
        return
    scale = min(1.0, 1600 / view_w, 1000 / view_h)
    new_w = max(320, int(view_w * scale))
    new_h = max(240, int(view_h * scale))
    if new_w != W or new_h != H:
        W, H = new_w, new_h
        K = H / 720.0
        F = 1.5 * H


def apply_window_icon(window_name=WIN):
    """Applies the custom assets/vision.ico icon to the OpenCV window and Windows taskbar."""
    if not sys.platform.startswith("win"):
        return
    icon_path = os.path.join(SCRIPT_DIR, "assets", "vision.ico")
    if not os.path.isfile(icon_path):
        return
    try:
        import ctypes
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, window_name)
        if not hwnd:
            return
        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x00000010
        hicon_big = user32.LoadImageW(0, os.path.abspath(icon_path), IMAGE_ICON, 32, 32, LR_LOADFROMFILE)
        hicon_small = user32.LoadImageW(0, os.path.abspath(icon_path), IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
        WM_SETICON = 0x0080
        if hicon_big:
            user32.SendMessageW(hwnd, WM_SETICON, 1, hicon_big)
        if hicon_small:
            user32.SendMessageW(hwnd, WM_SETICON, 0, hicon_small)
    except Exception:
        pass


def main():
    if sys.platform == "win32":
        try:
            import ctypes
            flags = 0x0001 | 0x0002 | 0x8000
            ctypes.windll.kernel32.SetErrorMode(flags)
            try:
                ctypes.windll.kernel32.SetThreadErrorMode(flags, None)
            except Exception:
                pass
        except Exception:
            pass

    # Open window and immediately render initial dark holographic frame so the window is never a white box
    cv2.namedWindow(WIN, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(WIN, W, H)
    apply_window_icon(WIN)

    init_frame = np.zeros((H, W, 3), dtype=np.uint8)
    cv2.circle(init_frame, (W // 2, H // 2), int(72 * K), C_MID, 2, cv2.LINE_AA)
    cv2.circle(init_frame, (W // 2, H // 2), int(108 * K), C_DEEP, 1, cv2.LINE_AA)
    cv2.putText(init_frame, "VISION // INITIALIZING HOLOGRAPHIC CORE...", (W // 2 - int(210 * K), H // 2 + int(125 * K)),
                cv2.FONT_HERSHEY_SIMPLEX, 0.52 * K, C_TEXT, 1, cv2.LINE_AA)
    cv2.imshow(WIN, init_frame)
    cv2.waitKey(1)

    tracker = HandTracker()
    particle_system = ParticleSystem(count=240)
    cv2.setMouseCallback(WIN, on_mouse)
    full = False                       # press F to toggle fullscreen
    t0 = last = time.time()
    last_burst_time = 0.0

    while True:
        frame_start = time.time()
        now = frame_start
        dt = max(1e-3, min(0.08, now - last))
        last = now

        telemetry = tracker.poll()

        # Update gesture status & holographic dynamics from telemetry
        last_burst_time = apply_hand_telemetry_to_hud(
            telemetry, S, W, H, dt, now, particle_system=particle_system, last_burst_time=last_burst_time
        )

        # Smooth screen translation
        S["offset_x"] += (S["target_offset_x"] - S["offset_x"]) * min(1.0, dt * 6.5)
        S["offset_y"] += (S["target_offset_y"] - S["offset_y"]) * min(1.0, dt * 6.5)

        # Update 3D particle dynamics
        particle_system.update(
            dt,
            fingertips_3d=telemetry.fingertip_points,
            palm_centers_3d=telemetry.palm_points,
            gesture=telemetry.active_gesture
        )

        # Rotational inputs (hand drag + mouse drag)
        dx = telemetry.drag_dx + S["mdx"]
        dy = telemetry.drag_dy + S["mdy"]
        S["mdx"] = S["mdy"] = 0.0

        if abs(dx) > 1e-5 or abs(dy) > 1e-5:         # active manual manipulation
            a_y, a_p = -dx * 6.0, -dy * 5.0
            S["yaw"] += a_y
            S["pitch"] += a_p
            S["vyaw"] = 0.6 * S["vyaw"] + 0.4 * (a_y / dt)
            S["vpitch"] = 0.6 * S["vpitch"] + 0.4 * (a_p / dt)
        else:                                         # inertia -> decay to slow ambient spin
            k = min(1.0, dt * 1.5)
            S["vyaw"] += (AUTO_SPEED - S["vyaw"]) * k
            S["vpitch"] += (0.0 - S["vpitch"]) * k
            S["yaw"] += S["vyaw"] * dt
            S["pitch"] += S["vpitch"] * dt

        S["pitch"] = max(-1.4, min(1.4, S["pitch"]))
        S["zoom"] += (S["zoom_t"] - S["zoom"]) * min(1.0, dt * 8.0)

        # Red palette transition while Vision is speaking
        target = 1.0 if vision_speaking() else 0.0
        if abs(target - RED_K[0]) > 0.002:
            RED_K[0] += (target - RED_K[0]) * min(1.0, dt * 7.0)
            set_palette(RED_K[0])
        elif RED_K[0] != target:
            RED_K[0] = target
            set_palette(target)

        # Render hologram frame
        img = render(S["yaw"], S["pitch"], S["zoom"], now - t0,
                     particle_system=particle_system, telemetry=telemetry)
        draw_scanline(img, now - t0)

        # Camera picture-in-picture tracking HUD (live frame or truthful unavailable/disconnected badge)
        if S.get("show_camera", True):
            draw_camera_pip(img, telemetry.preview_frame, K, telemetry=telemetry)
        draw_system_telemetry_panel(img, K, telemetry=telemetry)

        # Synchronize conversation dialogue from durable response queue + latest-state fallback
        poll_hud_responses(now=now)
        st_info = get_vision_state_info()
        cur_reply = st_info.get("result", "").strip()
        cur_req_id = str(st_info.get("request_id", "") or "")
        cur_state = str(st_info.get("state", "")).lower()
        seen_ids = _INPUT_STATE.setdefault("seen_response_ids", [])
        is_new_reply = bool(
            cur_reply and (
                (cur_req_id and cur_req_id != _INPUT_STATE["last_recorded_req_id"] and cur_req_id not in seen_ids)
                or (not cur_req_id and cur_reply != _INPUT_STATE["last_recorded_reply"])
            )
        )
        if is_new_reply:
            _INPUT_STATE["last_recorded_reply"] = cur_reply
            if cur_req_id:
                _INPUT_STATE["last_recorded_req_id"] = cur_req_id
                seen_ids.append(cur_req_id)
                if len(seen_ids) > 128:
                    seen_ids.pop(0)
            role_label = "ERROR" if cur_state == "error" else "VISION"
            _INPUT_STATE["chat_history"].append((role_label, cur_reply, now))
            if len(_INPUT_STATE["chat_history"]) > 12:
                _INPUT_STATE["chat_history"].pop(0)

        # Render chat history and holographic input bar
        draw_chat_history_overlay(img, W, H, K)
        draw_holographic_input_bar(img, W, H, K, now)

        cv2.imshow(WIN, img)

        key_ex = cv2.waitKeyEx(1)
        k = (key_ex & 0xFF) if key_ex >= 0 else 255
        try:
            if cv2.getWindowProperty(WIN, cv2.WND_PROP_VISIBLE) < 1:
                dispatch_hud_action("__EXIT_VISION__")
                break
        except cv2.error:
            dispatch_hud_action("__EXIT_VISION__")
            break
        sync_render_size()

        if _INPUT_STATE["active"]:
            is_shift = False
            if sys.platform == "win32":
                try:
                    import ctypes
                    is_shift = bool(ctypes.windll.user32.GetKeyState(0x10) & 0x8000)
                except Exception:
                    pass
            if _handle_input_key(key_ex, is_shift=is_shift) == "exit":
                break
        else:
            if k == ord("/"):
                _INPUT_STATE["active"] = True
            elif k == 27:
                dispatch_hud_action("__EXIT_VISION__")
                break
            elif k in (ord("c"), ord("C")):
                S["show_camera"] = not S.get("show_camera", True)
            elif k in (ord("+"), ord("=")):
                press("+")
            elif k in (ord("-"), ord("_")):
                press("-")
            elif k == ord("]"):
                GLOW[0] = min(3.0, GLOW[0] * 1.2)
            elif k == ord("["):
                GLOW[0] = max(0.2, GLOW[0] / 1.2)
            elif k == ord("r"):
                press("RESET")
            elif k == ord("f"):
                full = not full
                cv2.setWindowProperty(WIN, cv2.WND_PROP_FULLSCREEN,
                                      cv2.WINDOW_FULLSCREEN if full else cv2.WINDOW_NORMAL)

        # Maintain smooth target framerate (45-60 FPS)
        time.sleep(max(0.0, 1.0 / 45.0 - (time.time() - frame_start)))

    tracker.stop()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
