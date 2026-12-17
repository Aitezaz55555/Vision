import asyncio
import json
import math
import os
import queue
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import webbrowser
from datetime import datetime
from typing import Optional, Dict, Any, Tuple, List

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
        # NT-level hard error suppression (ProcessDefaultHardErrorMode = 12)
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

os.environ.setdefault("MPLCONFIGDIR", os.path.join(tempfile.gettempdir(), "matplotlib"))

# Ensure pythonw.exe (windowless launch) never fails on None stdout/stderr
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

import pyaudio
import speech_recognition as sr

from modules import (
    ConversationContext,
    launch_application, close_application, normalize_app_name, find_application_path, control_window,
    is_application_running, switch_to_application, open_project_in_vscode,
    control_volume, get_volume_level, adjust_brightness,
    lock_workstation, execute_shutdown, get_battery_info,
    get_performance_info, get_ram_info, get_running_apps, get_system_summary, capture_screenshot,
    open_website, search_web, sanitize_url,
    open_folder, list_files_in_folder, search_and_open_file, find_files_matching, summarize_local_document, create_safe_folder, get_recently_modified_files,
    match_deterministic_intent, parse_intent_with_ollama,
    ClapDetector, acquire_instance_lock, release_instance_lock,
    enable_startup, disable_startup, is_startup_enabled, get_startup_status,
    play_activation_chime, play_interrupt_cue,
    add_reminder, list_reminders, cancel_all_reminders, start_reminder_scheduler,
    StreamingTTSManager, split_stream_into_sentences, clean_text_for_speech,
    detect_conversation_mode, build_system_prompt, prepare_chat_messages, stream_ollama_tokens,
    transcribe_audio, init_whisper_async, is_whisper_ready, configure_audio_recognizer, PersistentMicrophone,
    save_memory as db_save_memory, get_memory as db_get_memory, search_memories as db_search_memories,
    list_all_memories as db_list_all_memories, delete_memory as db_delete_memory,
    append_conversation_turn as db_append_turn, build_memory_context_prompt as db_build_prompt,
    list_open_windows, find_window_by_name, focus_window, send_shortcut, type_text_native,
    prepare_whatsapp_message, execute_whatsapp_message, prepare_whatsapp_call, execute_whatsapp_call,
    open_whatsapp_chat,
    get_chess_manager,
    get_speaker_identifier,
    open_youtube_target, control_media_playback,
    get_gmail_client, get_outlook_client,
    check_permission, log_audit_event,
    get_task_planner, is_multistep_request,
)
from modules.memory_db import (
    save_memory_detailed as db_save_memory_detailed,
    retrieve_relevant_memories as db_retrieve_relevant,
    clear_all_memories as db_clear_all_memories,
)
from modules.audio_manager import AudioInputManager, is_wake_phrase
from modules.web_research import research_and_answer
from modules.diagnostics import setup_logging, validate_dependencies

# Global short-term conversation context
context = ConversationContext()

try:
    import edge_tts          # natural neural voices (needs internet)
    HAS_EDGE = True
except Exception:
    HAS_EDGE = False

try:
    import pygame
    HAS_PYGAME = True
except Exception:
    HAS_PYGAME = False

try:
    import pyttsx3
    HAS_PYTTSX3 = True
except Exception:
    HAS_PYTTSX3 = False

try:
    from ctypes import cast, POINTER
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    HAS_PYCAW = True
except Exception:
    HAS_PYCAW = False

try:
    from PIL import ImageGrab
    HAS_PIL = True
except Exception:
    HAS_PIL = False

try:
    import psutil
    HAS_PSUTIL = True
except Exception:
    HAS_PSUTIL = False


# ==================== CONFIG & PORTABLE PATHS ==================== #
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(SCRIPT_DIR, "vision_config.json")


def load_config():
    defaults = {
        "assistant_name": "Vision",
        "creator_name": "Taha",
        "ollama_model": "llama3.2:1b",
        "ollama_api_url": "http://127.0.0.1:11434",
        "tts_engine": "edge",
        "edge_voice": "en-US-ChristopherNeural",
        "edge_rate": "-12%",
        "edge_pitch": "-18Hz",
        "edge_volume": "+50%",
        "play_volume": 2.5,
        "ultron_effect": True,
        "clap_threshold": 2000,
        "data_dir": "data",
        "portable_mode": False,
        "portable_models_dir": "OllamaModels",
    }
    if os.path.isfile(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                defaults.update(loaded)
        except Exception as e:
            print(f"[Config] Error loading {CONFIG_FILE}: {e}")
    return defaults


CONFIG = load_config()

ASSISTANT_NAME = CONFIG.get("assistant_name", "Vision")
CREATOR_NAME = CONFIG.get("creator_name", "Taha")
OLLAMA_MODEL = os.environ.get("VISION_OLLAMA_MODEL", CONFIG.get("ollama_model", "llama3.2:1b"))
OLLAMA_API_URL = os.environ.get("OLLAMA_HOST", CONFIG.get("ollama_api_url", "http://127.0.0.1:11434"))

# Portable Data Directory (relative to project root on USB drive)
DATA_DIR_NAME = CONFIG.get("data_dir", "data")
DATA_DIR = os.path.join(SCRIPT_DIR, DATA_DIR_NAME)
os.makedirs(DATA_DIR, exist_ok=True)

MEMORY_FILE = os.path.join(DATA_DIR, "memory.json")
SCREENSHOTS_DIR = os.path.join(DATA_DIR, "screenshots")
PHOTOS_DIR = os.path.join(DATA_DIR, "photos")
LOGS_DIR = os.path.join(DATA_DIR, "logs")
os.makedirs(SCREENSHOTS_DIR, exist_ok=True)
os.makedirs(PHOTOS_DIR, exist_ok=True)
os.makedirs(LOGS_DIR, exist_ok=True)

STATE_FILE = os.path.join(DATA_DIR, "vision_state.txt")
FALLBACK_STATE_FILE = os.path.join(tempfile.gettempdir(), "vision_state.txt")
STATE_JSON_FILE = os.path.join(DATA_DIR, "vision_state.json")
FALLBACK_STATE_JSON = os.path.join(tempfile.gettempdir(), "vision_state.json")
INTERFACE_PATH = os.path.join(SCRIPT_DIR, "interface.py")
INTERFACE_ARGS = []

# ---- Voice ----
TTS_ENGINE = CONFIG.get("tts_engine", "edge")
EDGE_VOICE = CONFIG.get("edge_voice", "en-US-ChristopherNeural")
EDGE_RATE = CONFIG.get("edge_rate", "-12%")
EDGE_PITCH = CONFIG.get("edge_pitch", "-18Hz")
EDGE_VOLUME = CONFIG.get("edge_volume", "+50%")
PLAY_VOLUME = float(CONFIG.get("play_volume", 2.5))
ULTRON_EFFECT = bool(CONFIG.get("ultron_effect", True))
ULTRON_FX = ["compand", "0.02,0.2", "6:-70,-60,-20", "-5", "-90", "0.1",
             "pitch", "-80",
             "chorus", "0.7", "0.9", "55", "0.4", "0.25", "2", "-t",
             "equalizer", "2800", "1.0q", "+3",
             "bass", "+3",
             "pad", "0", "0.5",
             "reverb", "20", "50", "60",
             "norm", "-0.5"]
SOX_PATH = shutil.which("sox")
VOICE_CANDIDATES = ["Ralph", "Daniel", "Alex", "Fred"]
VOICE_RATE = 150

# ---- Double clap ----
CLAP_THRESHOLD = CONFIG.get("clap_threshold", "auto")
CLAP_MIN_INTERVAL = 0.10
CLAP_MAX_INTERVAL = 0.85
CLAP_DEBOUNCE = 0.08
AUDIO_CHUNK = 1024
AUDIO_RATE = 44100
AUDIO_FORMAT = pyaudio.paInt16
AUDIO_CHANNELS = 1

# ---- Listening ----
WAKE_LISTEN_TIMEOUT = 5
WAKE_PHRASE_TIME = 4
COMMAND_LISTEN_TIMEOUT = 6
COMMAND_PHRASE_TIME = 10
MAX_AUDIO_FAILURES = 3
CALIBRATION_INTERVAL = 120
WAKE_PHRASES = ["hey vision", "hey visions", "a vision", "hey vishon", "hey vizhan"]

# ==================== STATE ==================== #
conversation_mode = False
initial_clap_activation_done = False
clap_trigger_event = threading.Event()
audio_lock = threading.RLock()
audio_failure_count = 0
last_calibration_time = 0
interface_proc = None


def pick_voice():
    if sys.platform == "darwin":
        try:
            out = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=5).stdout
            for name in VOICE_CANDIDATES:
                if re.search(rf"^{re.escape(name)}\s", out, re.MULTILINE):
                    return name
        except Exception:
            pass
    return None


VOICE = pick_voice()


current_vision_state = "standby"


def get_vision_state() -> str:
    """Returns the current high-level vision operational state."""
    global current_vision_state
    return current_vision_state


_state_lock = threading.Lock()
_last_state_result = ""
_last_request_id = ""


def _atomic_write_json(path: str, data: dict):
    """Atomically write JSON via temp file + os.replace so readers never see partial files."""
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f)
        f.flush()
    os.replace(tmp_path, path)


def set_vision_state(state: str, text: str = "", result: str = "", mic_state: str = "",
                     error: str = "", request_id: str = "", tts_error: str = "",
                     hud_status: str = "", tts_state: str = "", preserve_result: bool = False):
    """Updates atomic visual state JSON and text files for the interface."""
    global current_vision_state, _last_state_result, _last_request_id
    with _state_lock:
        current_vision_state = state

        if preserve_result:
            if not result:
                result = _last_state_result
            if not request_id:
                request_id = _last_request_id
        else:
            if result:
                _last_state_result = result
            elif state in ("processing", "generating", "thinking"):
                _last_state_result = ""
            if request_id:
                _last_request_id = request_id

        resolved_mic = mic_state
        if not resolved_mic:
            if state == "speaking":
                resolved_mic = "SPEAKING"
            elif state == "listening":
                resolved_mic = "MIC ACTIVE"
            elif state == "speech_detected":
                resolved_mic = "SPEECH DETECTED"
            elif state == "transcribing":
                resolved_mic = "TRANSCRIBING"
            elif state == "transcription_complete":
                resolved_mic = "TRANSCRIPTION COMPLETE"
            elif state in ("processing", "thinking", "generating"):
                resolved_mic = "TEMPORARILY PAUSED"
            elif state == "interrupted":
                resolved_mic = "INTERRUPTED"
            elif state == "activating":
                resolved_mic = "MIC INITIALIZING"
            elif state == "monitoring":
                resolved_mic = "CLAP DETECTION ACTIVE"
            elif state in ("error", "mic_error"):
                resolved_mic = "MIC ERROR" if state == "mic_error" else "ERROR"
            elif state == "returning_to_listening":
                resolved_mic = "RETURNING_TO_LISTENING"
            elif conversation_mode:
                resolved_mic = "MIC ACTIVE"
            else:
                resolved_mic = "MIC STANDBY"

        resolved_hud = hud_status
        if not resolved_hud:
            if state in ("processing", "thinking", "understanding"):
                resolved_hud = "PROCESSING"
            elif state == "generating":
                resolved_hud = "GENERATING RESPONSE"
            elif state in ("response_ready", "executing"):
                resolved_hud = "RESPONSE READY"
            elif state == "error":
                resolved_hud = "ERROR"
            else:
                resolved_hud = "IDLE"

        state_obj = {
            "state": state,
            "hud_status": resolved_hud,
            "mic_state": resolved_mic,
            "tts_state": tts_state,
            "text": text,
            "result": result,
            "error": error,
            "tts_error": tts_error,
            "request_id": request_id,
            "timestamp": time.time(),
        }
        # Atomic JSON write
        for p in (STATE_JSON_FILE, FALLBACK_STATE_JSON):
            try:
                _atomic_write_json(p, state_obj)
            except Exception as e:
                print(f"[State Write Error] {p}: {e}")

        if request_id and result and state in ("response_ready", "error", "interrupted"):
            emit_hud_response(
                request_id=request_id,
                text=text,
                result=result,
                state=state,
                hud_status=resolved_hud,
                error=error,
            )

        # Write text for backward compatibility
        simple_txt = "speaking" if state == "speaking" else "idle"
        for p in (STATE_FILE, FALLBACK_STATE_FILE):
            try:
                with open(p, "w", encoding="utf-8") as f:
                    f.write(simple_txt)
            except Exception:
                pass


RESPONSES_DIR = os.path.join(DATA_DIR, "responses")
_resp_seq = 0
_resp_lock = threading.Lock()
_emitted_resp_keys: Dict[str, Tuple[str, str]] = {}


def emit_hud_response(
    request_id: str,
    text: str,
    result: str,
    state: str = "response_ready",
    hud_status: str = "RESPONSE READY",
    error: str = "",
    responses_dir: Optional[str] = None,
) -> Optional[str]:
    """
    Persist a terminal/displayable response into an atomic per-request file under data/responses/
    so rapid sequential completions never overwrite intermediate HUD replies.
    """
    global _resp_seq
    if not request_id or not result:
        return None
    target_dir = responses_dir or RESPONSES_DIR
    with _resp_lock:
        prev = _emitted_resp_keys.get(request_id)
        if prev == (state, result):
            return None
        _emitted_resp_keys[request_id] = (state, result)
        if len(_emitted_resp_keys) > 256:
            oldest_key = next(iter(_emitted_resp_keys))
            _emitted_resp_keys.pop(oldest_key, None)
        _resp_seq += 1
        seq = _resp_seq

    safe_rid = re.sub(r"[^A-Za-z0-9_.\-]", "_", str(request_id))[:80]
    fname = f"{int(time.time() * 1000)}_{seq:06d}_{safe_rid}.json"
    fpath = os.path.join(target_dir, fname)
    payload = {
        "seq": seq,
        "request_id": request_id,
        "text": text,
        "result": result,
        "state": state,
        "hud_status": hud_status,
        "error": error,
        "timestamp": time.time(),
    }
    try:
        _atomic_write_json(fpath, payload)
        return fpath
    except Exception as e:
        print(f"[Response Queue Error] {fpath}: {e}")
        return None


def set_speaking(flag):
    """Tell the interface whether Vision is speaking (interface turns red)."""
    set_vision_state("speaking" if flag else "idle")


set_speaking(False)

# ==================== SPEECH RECOGNIZER ==================== #
def get_microphone():
    """Return PersistentMicrophone with configured device_index if specified in config, else default."""
    cfg_idx = CONFIG.get("microphone_device_index", None)
    if cfg_idx is not None and isinstance(cfg_idx, int):
        try:
            return PersistentMicrophone(device_index=cfg_idx)
        except Exception:
            pass
    return PersistentMicrophone()


def create_recognizer():
    return configure_audio_recognizer(sr.Recognizer(), CONFIG)


recognizer = create_recognizer()


def calibrate_microphone_once(force=False):
    global last_calibration_time
    now = time.time()
    if not force and last_calibration_time and (now - last_calibration_time) < CALIBRATION_INTERVAL:
        return
    try:
        print("Calibrating microphone for ambient noise...")
        if audio_manager.calibrate(duration=0.8, force=force):
            recognizer.energy_threshold = audio_manager.recognizer.energy_threshold
            last_calibration_time = audio_manager._last_calibration_time or time.time()
            print(f"Microphone calibrated (energy threshold {int(audio_manager.recognizer.energy_threshold)})")
    except Exception as e:
        print(f"Microphone calibration notice: {e}")


def reset_audio_pipeline(reason="audio recovery"):
    global recognizer, audio_failure_count
    print(f"[Audio] Resetting recognizer: {reason}")
    audio_manager.reset_recognizer()
    recognizer = create_recognizer()
    audio_failure_count = 0


def note_audio_failure(reason):
    global audio_failure_count
    audio_failure_count += 1
    print(f"[Audio] warning ({audio_failure_count}/{MAX_AUDIO_FAILURES}): {reason}")
    if audio_failure_count >= MAX_AUDIO_FAILURES:
        reset_audio_pipeline(reason)


def on_wake_word_detected(phrase: str = ""):
    """Fired when unified standby monitor recognizes a wake phrase ('Hey Vision', etc.)."""
    print(f"\n[Voice Activation] Wake phrase recognized: '{phrase}'")
    set_vision_state("wake_word_detected", mic_state="WAKE-WORD LISTENING")
    play_activation_chime()
    activation_trigger_event.set()


audio_manager = AudioInputManager(
    config=CONFIG,
    audio_lock=audio_lock,
    state_callback=set_vision_state,
    on_double_clap=lambda: on_double_clap_detected(),
    on_wake_word=on_wake_word_detected,
)


def safe_listen(timeout=6, phrase_time=10, mode="command", active_source=None):
    """
    Listens for speech using the single-owner AudioInputManager and transcribes via STT.
    Reports truthful microphone and transcription states without silent failures.
    """
    res = audio_manager.capture_and_transcribe(timeout=timeout, phrase_time=phrase_time, mode=mode)
    if res.get("ok"):
        global audio_failure_count
        audio_failure_count = 0
        text = res["text"]
        print(f"Heard ({mode} via {res.get('engine', 'unknown')}): {text}")
        if mode != "wake":
            set_vision_state("processing", text=text, mic_state="TEMPORARILY PAUSED")
        return text

    status = res.get("status", "")
    err = res.get("error", "")
    if status in ("mic_error", "network_error", "model_unavailable", "error") and mode != "wake":
        note_audio_failure(err or status)
        if status == "mic_error":
            set_vision_state("mic_error", mic_state="MIC ERROR", error=err)
    return ""


def listen_for_command(timeout=COMMAND_LISTEN_TIMEOUT, phrase_time=COMMAND_PHRASE_TIME):
    return safe_listen(timeout, phrase_time, "command")


def listen_for_wake_word():
    return safe_listen(WAKE_LISTEN_TIMEOUT, WAKE_PHRASE_TIME, "wake")


# ==================== MEMORY ==================== #
def load_memory():
    default = {"name": "", "notes": [], "last_conversation": []}
    try:
        if not os.path.exists(MEMORY_FILE):
            with open(MEMORY_FILE, "w", encoding="utf-8") as f:
                json.dump(default, f, indent=4)
        with open(MEMORY_FILE, "r", encoding="utf-8") as f:
            memory = json.load(f)
        for key, val in default.items():
            memory.setdefault(key, val)
        return memory
    except Exception as e:
        print("Memory load error:", e)
        return default


def save_memory(memory):
    tmp_path = MEMORY_FILE + ".tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(memory, f, indent=4)
        os.replace(tmp_path, MEMORY_FILE)
    except Exception as e:
        print("Memory save error:", e)
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass


def save_conversation(user_text, vision_reply):
    memory = load_memory()
    memory["last_conversation"].append({
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "user": user_text,
        "vision": vision_reply,
    })
    memory["last_conversation"] = memory["last_conversation"][-10:]
    save_memory(memory)


# ==================== INTERFACE (interface.py runs as a separate process) ==================== #
def interface_running():
    return interface_proc is not None and interface_proc.poll() is None


def open_interface():
    global interface_proc
    if interface_running():
        return True
    if not os.path.exists(INTERFACE_PATH):
        speak("Sir, I could not find the interface file")
        return False
    try:
        interface_proc = subprocess.Popen([sys.executable, INTERFACE_PATH] + INTERFACE_ARGS, cwd=SCRIPT_DIR)
        print("Interface opened")
        return True
    except Exception as e:
        print("Interface start error:", e)
        speak("Sir, the interface failed to start")
        return False


def close_interface():
    global interface_proc
    if interface_running():
        try:
            interface_proc.terminate()
            interface_proc.wait(timeout=3)
        except Exception:
            try:
                interface_proc.kill()
            except Exception:
                pass
        interface_proc = None
        return True
    interface_proc = None
    return False


def shutdown_app():
    set_speaking(False)
    try:
        tts_manager.shutdown()
    except Exception:
        pass
    try:
        audio_manager.shutdown()
    except Exception:
        pass
    close_interface()
    try:
        release_instance_lock()
    except Exception:
        pass
    threading.Timer(0.5, os._exit, args=(0,)).start()


# ==================== SPEAK ==================== #
def _tmp(suffix):
    f = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
    f.close()
    return f.name


def _rm(*paths):
    for p in paths:
        if p and os.path.exists(p):
            try:
                os.remove(p)
            except Exception:
                pass


async def _edge_save(text, path):
    comm = edge_tts.Communicate(text, EDGE_VOICE, rate=EDGE_RATE, pitch=EDGE_PITCH, volume=EDGE_VOLUME)
    await comm.save(path)


def _tts_state_callback(state: str, text: str = "", result: str = "", tts_state: str = "", error: str = ""):
    """Preserve already-delivered HUD text result while TTS updates speaking/interrupted/error visual state."""
    if state == "tts_error":
        set_vision_state(
            "response_ready" if _last_state_result else "idle",
            text=text,
            tts_error=error,
            tts_state=tts_state or "TTS ERROR",
            preserve_result=True,
        )
        return
    set_vision_state(state, text=text, tts_state=tts_state, preserve_result=True)


# ==================== STREAMING TTS & INSTANT BARGE-IN ENGINE ==================== #
tts_manager = StreamingTTSManager(
    voice=EDGE_VOICE,
    rate=EDGE_RATE,
    pitch=EDGE_PITCH,
    volume=EDGE_VOLUME,
    state_callback=_tts_state_callback,
    microphone_factory=audio_manager.get_microphone,
    recognizer_factory=create_recognizer,
    audio_lock=audio_lock
)

# Backward-compatibility alias for tests and background listeners
tts_interrupted = tts_manager.cancel_event
tts_playing = tts_manager.is_playing

# Backward-compatibility hooks
speak_edge = None
speak_offline = None


def trigger_barge_in(reason: str = "user"):
    """Immediately halts audio playback, cancels Ollama generation, and notifies interface."""
    tts_manager.interrupt(reason=reason)


def speak(text):
    """Speaks a message with instant barge-in support. Never raises on TTS failure."""
    if not context.spoken_responses_enabled:
        print("[Silent Mode] vision:", text)
        return False

    cleaned = str(text).replace("\n", " ").strip().lstrip("-")
    if not cleaned:
        return False
    print("vision:", cleaned)
    if callable(speak_edge):
        try:
            speak_edge(cleaned)
            return True
        except Exception as e:
            print(f"[TTS Warning] speak_edge failed: {e}")
    try:
        tts_manager.speak_text(cleaned)
        return not bool(tts_manager.last_error)
    except Exception as e:
        tts_manager.last_error = f"TTS playback error: {e}"
        print(f"[TTS Warning] {tts_manager.last_error}")
        return False


def time_greeting():
    hour = datetime.now().hour
    return "Good morning" if hour < 12 else "Good afternoon" if hour < 17 else "Good evening"


# ==================== OLLAMA MANAGER & DETECTION ==================== #
def find_ollama_executable():
    """Locate ollama executable across PATH, standard Windows paths, and project-local paths."""
    cmd = shutil.which("ollama") or shutil.which("ollama.exe")
    if cmd:
        return cmd

    candidates = [
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe"),
        os.path.expandvars(r"%ProgramFiles%\Ollama\ollama.exe"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Ollama\ollama.exe"),
        os.path.join(SCRIPT_DIR, "Ollama", "ollama.exe"),
        os.path.join(SCRIPT_DIR, "ollama.exe"),
    ]
    for p in candidates:
        if os.path.isfile(p):
            return p
    return None


def is_ollama_service_running(host=None):
    """Check whether local Ollama service is reachable on its API."""
    import urllib.request
    url = (host or OLLAMA_API_URL).rstrip("/") + "/api/tags"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "VISION-Assistant"})
        with urllib.request.urlopen(req, timeout=2.5) as resp:
            return resp.status == 200
    except Exception:
        return False


def start_ollama_service():
    """Attempt to start local Ollama server if not currently running."""
    if is_ollama_service_running():
        return True

    exe = find_ollama_executable()
    if not exe:
        print("[Ollama] Could not locate ollama.exe on this system.")
        return False

    print(f"[Ollama] Starting local Ollama service using {exe}...")
    try:
        env = os.environ.copy()
        # Only use portable models if explicitly in portable mode with an existing populated directory
        if os.environ.get("VISION_PORTABLE") == "1" and CONFIG.get("portable_mode", False):
            portable_models = os.path.join(SCRIPT_DIR, CONFIG.get("portable_models_dir", "OllamaModels"))
            if os.path.isdir(portable_models) and os.listdir(portable_models):
                env["OLLAMA_MODELS"] = portable_models
                print(f"[Ollama] Portable models directory active: {portable_models}")

        if sys.platform.startswith("win"):
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen([exe, "serve"], env=env, creationflags=flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            subprocess.Popen([exe, "serve"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        for _ in range(16):
            time.sleep(0.5)
            if is_ollama_service_running():
                print("[Ollama] Local Ollama service is up and running!")
                return True
    except Exception as e:
        print(f"[Ollama] Error starting service: {e}")

    return is_ollama_service_running()


def get_installed_ollama_models():
    """Retrieve list of locally installed Ollama models via API."""
    import urllib.request
    url = OLLAMA_API_URL.rstrip("/") + "/api/tags"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "VISION-Assistant"})
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return [m.get("name", "") for m in data.get("models", [])]
    except Exception as e:
        return []


def verify_ollama_model(model_name=None):
    """
    Verify whether the target model or a compatible version is installed.
    Matches exact (e.g. 'llama3.2:1b') or base names (e.g. 'llama3.2:1b-instruct-q4_K_M').
    """
    target_model = model_name or OLLAMA_MODEL
    models = get_installed_ollama_models()
    for m in models:
        if m == target_model:
            return True, m
        if target_model.startswith(m) or m.startswith(target_model):
            return True, m
        if m.split(":")[0] == target_model.split(":")[0]:
            return True, m
    return False, target_model


def check_ollama_status(auto_start: bool = True) -> dict:
    """
    Diagnose Ollama availability and model readiness with explicit failure modes:
    - connection_error: server unreachable / refused / not installed
    - timeout: /api/tags timed out
    - model_unavailable: server reachable, but no compatible model is installed
    - ok: server reachable and active_model resolved
    """
    import urllib.request
    import urllib.error
    url = OLLAMA_API_URL.rstrip("/") + "/api/tags"

    def _probe():
        req = urllib.request.Request(url, headers={"User-Agent": "VISION-Assistant"})
        with urllib.request.urlopen(req, timeout=2.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return [m.get("name", "") for m in data.get("models", [])]

    models = None
    last_err = None
    try:
        models = _probe()
    except urllib.error.URLError as e:
        last_err = e
    except Exception as e:
        last_err = e

    if models is None and auto_start:
        if start_ollama_service():
            try:
                models = _probe()
                last_err = None
            except Exception as e:
                last_err = e

    if models is None:
        err_str = str(last_err or "Unknown connection error")
        err_lower = err_str.lower()
        if "timed out" in err_lower or "timeout" in err_lower:
            return {
                "ok": False,
                "status": "timeout",
                "message": f"Ollama server at {OLLAMA_API_URL} timed out while listing models.",
                "models": [],
                "active_model": "",
            }
        exe = find_ollama_executable()
        if not exe:
            msg = "Ollama is not installed or ollama.exe was not found on this system."
        else:
            msg = f"Cannot connect to local Ollama server at {OLLAMA_API_URL} ({err_str}). Please start Ollama."
        return {
            "ok": False,
            "status": "connection_error",
            "message": msg,
            "models": [],
            "active_model": "",
        }

    if not models:
        return {
            "ok": False,
            "status": "model_unavailable",
            "message": f"Ollama is running, but no models are installed. Run: ollama pull {OLLAMA_MODEL}",
            "models": [],
            "active_model": "",
        }

    for m in models:
        if m == OLLAMA_MODEL or OLLAMA_MODEL.startswith(m) or m.startswith(OLLAMA_MODEL) or m.split(":")[0] == OLLAMA_MODEL.split(":")[0]:
            return {
                "ok": True,
                "status": "ok",
                "message": "Ollama ready",
                "models": models,
                "active_model": m,
            }

    fallback_model = models[0]
    print(f"[Ollama] Model '{OLLAMA_MODEL}' not found. Seamlessly using installed model '{fallback_model}'.")
    update_config("ollama_model", fallback_model)
    return {
        "ok": True,
        "status": "ok",
        "message": f"Ollama ready (using {fallback_model})",
        "models": models,
        "active_model": fallback_model,
    }


# ==================== STREAMING CONVERSATIONAL AI (Ollama) ==================== #
def stream_conversational_response(prompt: str, request_id: str = "") -> Tuple[bool, str]:
    """
    Streams conversational AI response from Ollama, collects generated text independently of TTS,
    immediately publishes the text response to the HUD, and triggers TTS playback separately.
    Returns: (was_interrupted: bool, full_reply: str)
    """
    diag = check_ollama_status(auto_start=True)
    if not diag["ok"]:
        msg = diag["message"]
        print(f"[Ollama {diag['status']}] {msg}")
        set_vision_state("error", text=prompt, result=msg, error=msg, request_id=request_id, hud_status="ERROR")
        speak(msg)
        return False, msg

    active_model = diag["active_model"]
    memory = load_memory()
    mode, messages = prepare_chat_messages(
        user_prompt=prompt,
        context=context,
        memory=memory,
        assistant_name=ASSISTANT_NAME,
        creator_name=CREATOR_NAME
    )

    print(f"[Ollama Chat] Streaming response in mode='{mode}' model='{active_model}'...")
    set_vision_state("generating", text=prompt, request_id=request_id, hud_status="GENERATING RESPONSE")
    tts_manager.cancel_event.clear()

    import ollama
    ollama_err: Dict[str, str] = {}
    token_gen = stream_ollama_tokens(
        ollama_client=ollama,
        model_name=active_model,
        messages=messages,
        cancel_event=tts_manager.cancel_event,
        max_tokens=600 if mode == "detailed" else (400 if mode == "entertainment" else 350),
        error_out=ollama_err,
    )

    sentence_gen = split_stream_into_sentences(token_gen, tts_manager.cancel_event)
    generated_sentences: List[str] = []

    # Optional concurrent TTS feeder queue (decoupled from text collection)
    tts_queue: Optional[queue.Queue] = queue.Queue() if context.spoken_responses_enabled else None
    tts_thread: Optional[threading.Thread] = None
    tts_result = {"interrupted": False, "error": ""}

    if tts_queue is not None:
        def _tts_iter():
            while True:
                item = tts_queue.get()
                if item is None:
                    break
                yield item

        def _tts_runner():
            try:
                interrupted, _ = tts_manager.speak_stream(_tts_iter())
                tts_result["interrupted"] = interrupted
                tts_result["error"] = tts_manager.last_error
            except Exception as e:
                tts_result["error"] = f"TTS error: {e}"
                print(f"[TTS Warning] {tts_result['error']}")

        tts_thread = threading.Thread(target=_tts_runner, daemon=True)
        tts_thread.start()

    try:
        for sentence in sentence_gen:
            if sentence:
                generated_sentences.append(sentence)
                if tts_queue is not None:
                    tts_queue.put(sentence)
    finally:
        if tts_queue is not None:
            tts_queue.put(None)

    if ollama_err and not generated_sentences:
        err_msg = ollama_err.get("message", "Ollama generation failed.")
        print(f"[Ollama {ollama_err.get('type', 'error')}] {err_msg}")
        if tts_thread is not None:
            tts_thread.join(timeout=1.0)
        set_vision_state("error", text=prompt, result=err_msg, error=err_msg, request_id=request_id, hud_status="ERROR")
        speak(err_msg)
        return False, err_msg

    full_reply = " ".join(generated_sentences).strip()
    was_cancelled = tts_manager.cancel_event.is_set()

    if full_reply:
        context.add_turn(prompt, full_reply, "chat")
        save_conversation(prompt, full_reply)
        # Immediately publish generated text to HUD BEFORE/INDEPENDENTLY of TTS completion!
        set_vision_state(
            "response_ready",
            text=prompt,
            result=full_reply,
            request_id=request_id,
            hud_status="RESPONSE READY"
        )

    # Wait for independent TTS worker to finish (if enabled) so sequential commands don't overlap speech
    if tts_thread is not None:
        tts_thread.join()

    tts_err = tts_result.get("error", "") or tts_manager.last_error
    if tts_err and full_reply:
        # Preserve visible text response and report TTS error separately
        set_vision_state(
            "response_ready",
            text=prompt,
            result=full_reply,
            request_id=request_id,
            tts_error=tts_err,
            hud_status="RESPONSE READY"
        )

    was_interrupted = was_cancelled or tts_result.get("interrupted", False)
    if was_interrupted:
        print("\n[Barge-In] Conversational generation and playback stopped!")
        set_vision_state("interrupted", preserve_result=True)
        time.sleep(0.2)
        set_vision_state("listening", preserve_result=True)

    return was_interrupted, full_reply


def ask_local_ai(prompt: str) -> str:
    """Non-streaming backward-compatibility wrapper."""
    _, reply = stream_conversational_response(prompt)
    return reply


# ==================== BASIC ACTIONS ==================== #
def open_path(path):
    """Cross-platform path/file opener: os.startfile on Windows, open on macOS, xdg-open on Linux."""
    try:
        if sys.platform.startswith("win"):
            os.startfile(os.path.abspath(path))
        elif sys.platform == "darwin":
            subprocess.run(["open", path])
        else:
            subprocess.run(["xdg-open", path])
    except Exception as e:
        print("Error opening path:", e)


def open_folder_anywhere(name):
    try:
        target = name.strip().lower()
        if sys.platform.startswith("win"):
            search_roots = [
                os.path.expanduser("~/Desktop"),
                os.path.expanduser("~/Documents"),
                os.path.expanduser("~/Downloads"),
                os.path.expanduser("~"),
            ]
            found = None
            for root in search_roots:
                if not os.path.isdir(root):
                    continue
                try:
                    for entry in os.scandir(root):
                        if entry.is_dir() and target in entry.name.lower():
                            found = entry.path
                            break
                except Exception:
                    continue
                if found:
                    break

            if found:
                speak("Opening folder")
                open_path(found)
            else:
                speak("Folder not found Sir")
        else:
            result = subprocess.run(["mdfind", name], capture_output=True, text=True)
            folders = [f for f in result.stdout.strip().split("\n") if os.path.isdir(f)]
            if folders:
                speak("Opening folder")
                subprocess.run(["open", folders[0]])
            else:
                speak("Folder not found Sir")
    except Exception as e:
        print("Folder search error:", e)
        speak("Error while opening folder")


def create_folder(name):
    try:
        path = os.path.join(os.path.expanduser("~/Desktop"), name)
        if os.path.exists(path):
            speak("Folder already exists")
        else:
            os.makedirs(path)
            speak(f"Folder {name} created successfully")
    except Exception as e:
        print("Folder error:", e)
        speak("Error creating folder")


def play_song(song):
    """Opens YouTube search results for the song."""
    if not song:
        speak("Please tell me the song name.")
        return
    speak(f"Playing {song} on YouTube")
    webbrowser.open(f"https://www.youtube.com/results?search_query={urllib.parse.quote(song)}")


def take_screenshot():
    os.makedirs(SCREENSHOTS_DIR, exist_ok=True)
    path = os.path.join(SCREENSHOTS_DIR, f"screenshot_{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}.png")
    success = False
    if HAS_PIL:
        try:
            img = ImageGrab.grab()
            img.save(path)
            success = True
        except Exception as e:
            print("PIL ImageGrab error:", e)

    if not success and sys.platform == "darwin" and shutil.which("screencapture"):
        try:
            subprocess.run(["screencapture", "-x", path])
            success = True
        except Exception:
            pass

    if success and os.path.exists(path):
        open_path(path)
        return path

    speak("Failed to take screenshot Sir")
    return None


def take_photo():
    try:
        import cv2
        camera = cv2.VideoCapture(0)
        if not camera.isOpened():
            speak("Camera not found")
            return None
        speak("Opening camera. Get ready.")
        time.sleep(3)
        ret, frame = camera.read()
        camera.release()
        if not ret:
            speak("Failed to capture photo")
            return None
        os.makedirs(PHOTOS_DIR, exist_ok=True)
        path = os.path.join(PHOTOS_DIR, f"photo_{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}.jpg")
        cv2.imwrite(path, frame)
        open_path(path)
        speak("Photo captured successfully")
        return path
    except Exception as e:
        print("Camera error:", e)
        speak("Error while taking photo")
        return None


PERMISSION_HINT = "Sorry Sir, I could not do that. Please allow permission for audio control."
VOLUME_STEP = 10


def run_osascript(script):
    try:
        result = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=10)
        if result.returncode != 0:
            print("osascript error:", result.stderr.strip())
            return None
        return result.stdout.strip()
    except Exception as e:
        print("osascript exception:", e)
        return None


def _to_int(value, default=None):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


# Volume control is handled by modules.system.control_volume


def get_battery_status():
    if HAS_PSUTIL:
        try:
            battery = psutil.sensors_battery()
            if battery is not None:
                pct = int(battery.percent)
                charging = battery.power_plugged
                reply = f"Battery is at {pct} percent and {'charging' if charging else 'not charging'}"
                speak(reply)
                return reply
        except Exception as e:
            print("psutil battery error:", e)

    if sys.platform.startswith("win"):
        try:
            import ctypes
            class SYSTEM_POWER_STATUS(ctypes.Structure):
                _fields_ = [
                    ('ACLineStatus', ctypes.c_byte),
                    ('BatteryFlag', ctypes.c_byte),
                    ('BatteryLifePercent', ctypes.c_byte),
                    ('SystemStatusFlag', ctypes.c_byte),
                    ('BatteryLifeTime', ctypes.c_ulong),
                    ('BatteryFullLifeTime', ctypes.c_ulong),
                ]
            status = SYSTEM_POWER_STATUS()
            if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
                pct = status.BatteryLifePercent
                if pct != 255:
                    charging = status.ACLineStatus == 1
                    reply = f"Battery is at {pct} percent and {'charging' if charging else 'not charging'}"
                    speak(reply)
                    return reply
        except Exception as e:
            print("Windows battery error:", e)

    if sys.platform == "darwin":
        try:
            out = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=5).stdout
            m = re.search(r"(\d+)%", out)
            if m:
                charging = re.search(r"\bcharging\b|\bfinishing charge\b", out) and "discharging" not in out
                reply = f"Battery is at {m.group(1)} percent and {'charging' if charging else 'not charging'}"
                speak(reply)
                return reply
        except Exception as e:
            print("pmset battery error:", e)

    reply = "I could not read the battery level or your system is connected to AC power without a battery"
    speak(reply)
    return reply


def open_app(app_name):
    if app_name == "youtube":
        reply = "Opening YouTube"
        speak(reply)
        webbrowser.open("https://youtube.com")
    elif app_name in ("safari", "edge", "browser"):
        reply = "Opening browser"
        speak(reply)
        if sys.platform.startswith("win"):
            try:
                subprocess.Popen(["cmd", "/c", "start", "msedge"], shell=True)
            except Exception:
                webbrowser.open("https://google.com")
        elif sys.platform == "darwin":
            subprocess.run(["open", "-a", "Safari"])
        else:
            webbrowser.open("https://google.com")
    elif app_name == "chrome":
        reply = "Opening Chrome"
        speak(reply)
        if sys.platform.startswith("win"):
            try:
                subprocess.Popen(["cmd", "/c", "start", "chrome"], shell=True)
            except Exception:
                webbrowser.open("https://google.com")
        elif sys.platform == "darwin":
            subprocess.run(["open", "-a", "Google Chrome"])
        else:
            webbrowser.open("https://google.com")
    else:
        reply = "Sorry Sir, I do not know that app"
        speak(reply)
    return reply


def introduce_yourself():
    name = load_memory().get("name", "").strip()
    known = f" I remember you, {name}." if name else ""
    speak(f"Hello. I am {ASSISTANT_NAME}. Created by {CREATOR_NAME}.{known} "
          "I am not just an assistant. I am fast, intelligent, and always watching. What is your command?")


# ==================== ACTIVE MODE ==================== #
dictation_active = False

def enter_active_mode():
    global conversation_mode
    conversation_mode = True
    set_vision_state("activating", mic_state="MIC INITIALIZING")


def exit_active_mode():
    global conversation_mode, dictation_active
    conversation_mode = False
    dictation_active = False
    set_vision_state("monitoring", mic_state="MICROPHONE OFF")
    print("\n[Standby] Vision is in background standby. Say 'Vision' or clap twice to activate!")


def run_active_listening_loop():
    global dictation_active, conversation_mode
    print("[Active mode] Continuous listening ON...")
    silence_count = 0
    max_silence = 12  # ~60s of complete idle silence before returning to standby

    set_vision_state("listening", mic_state="LISTENING")

    while conversation_mode:
        try:
            if dictation_active:
                set_vision_state("dictation", mic_state="LISTENING")
                phrase = safe_listen(COMMAND_LISTEN_TIMEOUT, COMMAND_PHRASE_TIME, mode="dictation")
                if phrase:
                    silence_count = 0
                    if re.search(r"\b(?:stop dictation|exit dictation|end dictation)\b", phrase, re.I):
                        dictation_active = False
                        speak("Dictation stopped Sir.")
                        set_vision_state("listening", mic_state="LISTENING")
                    else:
                        print(f"[Dictation] {phrase}")
                        set_vision_state("dictation", text=phrase, mic_state="TRANSCRIBING")
                        dictation_path = os.path.join(DATA_DIR, "dictation.txt")
                        os.makedirs(DATA_DIR, exist_ok=True)
                        with open(dictation_path, "a", encoding="utf-8") as f:
                            f.write(phrase + "\n")
                        set_vision_state("dictation", mic_state="LISTENING")
                else:
                    silence_count += 1
                    health = audio_manager.get_mic_health()
                    if not health["ok"]:
                        time.sleep(0.45)
                    elif silence_count >= max_silence:
                        print("[Active mode] Inactivity timeout. Returning to background standby.")
                        exit_active_mode()
                        break
                    time.sleep(0.04)
            else:
                command = safe_listen(COMMAND_LISTEN_TIMEOUT, COMMAND_PHRASE_TIME, mode="command")
                if command:
                    silence_count = 0
                    set_vision_state("processing", text=command, mic_state="TEMPORARILY PAUSED")
                    submit_voice_command(command)
                    if not conversation_mode:
                        break
                    # Automatically and seamlessly return to listening for next command!
                    set_vision_state("returning_to_listening", mic_state="RETURNING_TO_LISTENING")
                    time.sleep(0.12)
                else:
                    silence_count += 1
                    health = audio_manager.get_mic_health()
                    if not health["ok"]:
                        time.sleep(0.45)
                    elif silence_count >= max_silence:
                        print("[Active mode] Inactivity timeout. Returning to background standby.")
                        exit_active_mode()
                        break
                    time.sleep(0.04)
        except Exception as e:
            print(f"[Active mode] Listening loop recovery note: {e}")
            set_vision_state("listening", mic_state="LISTENING", error=str(e))
            time.sleep(0.2)


# ==================== COMMAND UNDERSTANDING ==================== #
FILLER_PHRASES = ["can you", "could you", "would you", "will you", "can u", "please", "kindly",
                  "zara", "jara", "ek baar", "yaar", "bhai", "mere liye", "for me", "hey", "okay", "ok", "vision"]
OPEN_WORDS = ["open", "launch", "start", "run", "kholo", "khol", "kholna", "kholiye", "kholdo",
              "khol do", "khol de", "chalu", "chalao", "chala do", "chalana"]
APP_ALIASES = {
    "youtube": ["youtube", "you tube"],
    "safari": ["safari"],
    "chrome": ["google chrome", "chrome", "crome"],
    "edge": ["edge", "microsoft edge", "ms edge", "browser", "internet explorer"],
}
PLAY_WORDS = ["play", "bajao", "baja do", "bajana", "sunao", "suna do", "sunna", "lagao", "laga do"]
SONG_WORDS = ["song", "songs", "gana", "gaana", "gaane", "music"]
SEARCH_WORDS = ["search", "find", "look up", "dhundo", "dhundh", "dhoondo", "khojo", "khoj"]
CREATE_WORDS = ["create", "make", "new", "generate", "banao", "bana do", "bana", "naya", "nayi"]
CLEAR_WORDS = ["clear", "reset", "delete", "erase", "wipe", "mita", "hata", "bhula", "saaf"]
INTERFACE_WORDS = ["interface", "hologram", "holo gram", "holographic", "holo"]
VOLUME_WORDS = ["volume", "sound", "awaaz", "awaz", "avaaz", "aawaz"]
UP_WORDS = ["increase", "up", "raise", "badhao", "badha", "badhana", "zyada", "jyada", "tez", "louder", "more", "higher", "high"]
DOWN_WORDS = ["decrease", "down", "lower", "reduce", "kam", "kamm", "kum", "dheema", "dheemi", "less", "quieter", "low"]
NUM_WORDS = {"zero": 0, "ten": 10, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
             "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100}
QUESTION_STARTS = ("what", "why", "how", "who", "when", "where", "which", "tell me", "explain",
                   "kya", "kaun", "kyun", "kyu", "kaise", "kitna", "kitne", "kab", "kahan", "batao")

SLEEP_RE = re.compile(r"\b(?:go to sleep|sleep mode|sleep now|sleep vision|vision sleep|stop listening|"
                      r"so jao|so ja|chup ho jao|chup ho ja|chup raho|take a break)\b")
STOP_RE = re.compile(r"\b(?:(?:stop|exit|quit|shut ?down|terminate|close|band)\s+(?:karo\s+)?vision|"
                     r"vision\s+(?:stop|exit|quit|shut ?down|terminate|band(?:\s+(?:karo|ho\s+jao|kar\s+do))?)|"
                     r"exit program|quit program)\b")


def _pattern(words):
    return r"\b(?:" + "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True)) + r")\b"


def has_any(text, words):
    return re.search(_pattern(words), text) is not None


def strip_words(text, words):
    return re.sub(r"\s+", " ", re.sub(_pattern(words), " ", text)).strip()


def prepare_command(text):
    """Returns (raw, cmd): raw = lowercase without punctuation, cmd = raw without filler words."""
    raw = re.sub(r"[.,!?;:\"]", " ", text.lower())
    raw = re.sub(r"\s+", " ", raw).strip()
    return raw, strip_words(raw, FILLER_PHRASES)


def find_app(text):
    best, best_len = None, 0
    for app_name, aliases in APP_ALIASES.items():
        for alias in aliases:
            if re.search(rf"\b{re.escape(alias)}\b", text) and len(alias) > best_len:
                best, best_len = app_name, len(alias)
    return best


def looks_like_question(cmd):
    return cmd.startswith(QUESTION_STARTS) or cmd.endswith(" kya hai")


def parse_level_request(cmd):
    """Returns (mode, value): ('set', 0-100) / ('up'|'down', step|None) / (None, None)."""
    direction = "down" if has_any(cmd, DOWN_WORDS) else "up" if has_any(cmd, UP_WORDS) else None
    m = re.search(r"\bby\s+(\d{1,3})\b", cmd) or re.search(r"\b(\d{1,3})\s+(?:percent\s+)?se\b", cmd)
    if m and direction:
        return direction, min(100, int(m.group(1)))
    m = re.search(r"\b(\d{1,3})\b", cmd)
    if m:
        return "set", min(100, int(m.group(1)))
    for word, num in NUM_WORDS.items():
        if re.search(rf"\b{word}\b", cmd):
            return "set", num
    if has_any(cmd, ["full", "max", "maximum"]):
        return "set", 100
    if has_any(cmd, ["half"]):
        return "set", 50
    if has_any(cmd, ["min", "minimum"]):
        return "set", 0
    return (direction, None) if direction else (None, None)


def detect_intent(cmd, raw):
    """Rule-based intent detection. Returns (intent, args) or (None, {})."""
    toks = cmd.split()
    app_found = find_app(cmd)

    if SLEEP_RE.search(raw) or ("sleep" in toks and len(toks) <= 3):
        return "sleep", {}
    if STOP_RE.search(raw):
        return "stop", {}

    if has_any(cmd, ["battery"]):
        return "battery", {}

    if has_any(cmd, INTERFACE_WORDS):
        if has_any(cmd, ["close", "stop", "exit", "quit", "hide", "off", "band", "hatao", "hata", "kill"]):
            return "interface", {"action": "close"}
        return "interface", {"action": "open"}

    if has_any(cmd, ["unmute"]):
        return "volume", {"mode": "unmute", "value": None}
    if has_any(cmd, ["mute"]):
        return "volume", {"mode": "mute", "value": None}
    if has_any(cmd, VOLUME_WORDS):
        mode, value = parse_level_request(cmd)
        if mode:
            return "volume", {"mode": mode, "value": value}

    # memory: name
    if has_any(cmd, ["my name", "mera naam", "mera name", "call me"]):
        if has_any(cmd, ["what", "kya", "do you know", "batao", "pata", "who"]):
            return "get_name", {}
        m = re.search(r"(?:my name is|my name's|call me|mera naam|mera name)\s+(.+?)(?:\s+(?:hai|he|h|hain))?$", cmd)
        return "set_name", {"name": m.group(1).strip() if m else ""}

    # memory: notes / history
    m = re.search(r"\b(?:remember this|remember that|yaad rakho|yaad rakhna|note this|note down|note kar lo|note karo|note kar)\b\s*(?:ki\s+|that\s+)?(.*)$", cmd)
    if m:
        return "add_note", {"note": m.group(1).strip()}
    if has_any(cmd, ["notes"]):
        return ("clear_notes", {}) if has_any(cmd, CLEAR_WORDS) else ("show_notes", {})
    if has_any(cmd, ["what did we talk about", "last conversation", "previous conversation", "chat history",
                     "humne kya baat", "hamne kya baat", "pichli baat", "pehle kya baat"]):
        return "history", {}
    if has_any(cmd, ["memory"]) and has_any(cmd, CLEAR_WORDS):
        return "clear_memory", {}

    if has_any(cmd, ["tell me about yourself", "introduce yourself", "who are you", "what are you",
                     "apne bare mein", "apne baare mein", "apna parichay", "tum kaun ho", "aap kaun ho",
                     "kaun ho tum", "kaun ho aap"]):
        return "introduce", {}

    if has_any(cmd, ["screenshot", "screen shot", "screen capture", "capture screen", "capture the screen"]):
        return "screenshot", {}
    if has_any(cmd, ["photo", "picture", "selfie", "pic"]) and (
        has_any(cmd, ["take", "click", "capture", "nikalo", "nikal", "khicho", "kheencho", "le lo", "lo", "lena", "kar"])
        or "selfie" in toks
    ):
        return "take_photo", {}

    # folders
    if has_any(cmd, ["folder"]) and has_any(cmd, CREATE_WORDS):
        name = ""
        m = re.search(r"(?:named|called)\s+(.+)$", cmd)
        if m:
            name = m.group(1)
        else:
            m = re.search(r"(.+?)\s+(?:naam|name)\s+(?:ka|ki|se)\s+folder", cmd)
            if m:
                name = strip_words(m.group(1), CREATE_WORDS + ["a", "the", "ek", "folder"])
        return "create_folder", {"name": strip_words(name, ["folder", "on desktop", "desktop"]) if name else ""}
    if has_any(cmd, ["folder"]) and has_any(cmd, OPEN_WORDS + ["show", "dikhao", "dikha do", "find", "dhundo"]):
        name = strip_words(cmd, OPEN_WORDS + ["show", "dikhao", "dikha do", "find", "dhundo", "folder", "the", "my", "a",
                                              "ka", "ki", "ko", "me", "mein", "wala", "mera", "meri", "mujhe"])
        return "open_folder", {"name": name}

    # search
    if has_any(cmd, SEARCH_WORDS):
        platform = "youtube" if app_found == "youtube" else "google"
        query = strip_words(cmd, SEARCH_WORDS + ["youtube", "you tube", "google", "on", "in", "for", "at", "about",
                                                 "par", "pe", "per", "mein", "me", "se", "ko", "ka", "ki", "karo",
                                                 "kar", "do", "de", "kardo", "the", "a"])
        return "search", {"platform": platform, "query": query}

    # play song
    if has_any(cmd, PLAY_WORDS) or (has_any(cmd, SONG_WORDS) and has_any(cmd, OPEN_WORDS)):
        song = strip_words(cmd, PLAY_WORDS + OPEN_WORDS + SONG_WORDS + [
            "video", "youtube", "you tube", "on", "pe", "par", "per", "mujhe", "ek", "the", "a", "for", "me", "mein",
            "ka", "ki", "ko", "do", "de", "karo", "kar", "hai", "chahiye", "suna", "baja", "laga", "chala"])
        return "play_song", {"song": song}

    # open app
    if app_found and (has_any(cmd, OPEN_WORDS) or cmd in [a for al in APP_ALIASES.values() for a in al]):
        return "open_app", {"app": app_found}

    return None, {}


# ==================== INTENT EXECUTION ==================== #
def ask_followup(question, timeout=8, phrase_time=8):
    speak(question)
    return listen_for_command(timeout=timeout, phrase_time=phrase_time)


_intent_result_tls = threading.local()


def _record_tls_result(res):
    _intent_result_tls.last_result = res
    return res


def execute_intent_result(intent, args, original_command):
    """
    Execute an intent and return a consistent ActionResult contract.
    Preserves compatibility with callers/tests that mock execute_intent().
    """
    from modules.action_result import normalize_action_result
    _intent_result_tls.last_result = None
    raw = execute_intent(intent, args, original_command)
    tls_res = getattr(_intent_result_tls, "last_result", None)
    _intent_result_tls.last_result = None
    if tls_res is not None and isinstance(raw, str) and raw == tls_res.message:
        return tls_res
    return normalize_action_result(intent, raw)


def execute_intent(intent, args, original_command):
    from modules.action_result import ActionStatus, make_action_result, normalize_action_result
    reply = ""

    # Execution-boundary capability & argument enforcement
    allowed, perm_msg, _ = check_permission(
        intent,
        args if isinstance(args, dict) else {},
        raw_text=str(original_command or ""),
    )
    if not allowed:
        _record_tls_result(make_action_result(intent, ActionStatus.FAILED, perm_msg, error="permission_denied"))
        speak(perm_msg)
        return perm_msg

    # Windows Applications
    if intent == "open_app":
        from modules.apps import launch_application_verified
        app_target = args.get("app", "")
        res = launch_application_verified(app_target)
        reply = res.message
        if res.status != ActionStatus.FAILED:
            context.update_action("open_app", {"app": res.target or app_target}, reply)
        log_audit_event(
            "open_app_result",
            actor="executor",
            target=str(app_target),
            status=res.status.lower(),
            details=res.evidence,
        )
        _record_tls_result(res)
        speak(reply)
        return reply

    elif intent == "close_app":
        app_target = args.get("app", "")
        ok, reply = close_application(app_target)
        context.update_action("close_app", {"app": app_target}, reply)
        _record_tls_result(normalize_action_result("close_app", (ok, reply, app_target), evidence={"app": app_target}))
        speak(reply)

    elif intent == "switch_app":
        app_target = args.get("app", "")
        ok, reply = switch_to_application(app_target)
        if ok:
            context.update_action("open_app", {"app": app_target}, reply)
        _record_tls_result(normalize_action_result("switch_app", (ok, reply, app_target), evidence={"app": app_target}))
        speak(reply)

    elif intent == "check_app_running":
        app_target = args.get("app", "")
        running, reply = is_application_running(app_target)
        _record_tls_result(make_action_result("check_app_running", ActionStatus.COMPLETED, reply, evidence={"running": running, "app": app_target}, target=app_target))
        speak(reply)

    elif intent == "open_project_vscode":
        proj = args.get("project", "vision")
        ok, reply = open_project_in_vscode(proj)
        if ok:
            context.update_action("open_app", {"app": "vscode"}, reply)
        _record_tls_result(normalize_action_result("open_project_vscode", (ok, reply, "vscode"), evidence={"project": proj}))
        speak(reply)

    elif intent == "create_folder":
        fname = args.get("name", "")
        loc = args.get("location", "desktop")
        ok, reply, path = create_safe_folder(fname, location=loc)
        if ok and path:
            context.update_action("open_folder", {"folder": path}, reply)
        _record_tls_result(normalize_action_result("create_folder", (ok, reply, path), evidence={"path": path}))
        speak(reply)

    elif intent == "clarify_action":
        act = args.get("action", "do that")
        reply = f"Which application or target would you like me to {act}, Sir?"
        _record_tls_result(make_action_result("clarify_action", ActionStatus.UNCERTAIN, reply, evidence={"action": act}))
        speak(reply)

    # Browser & Web
    elif intent == "open_site":
        site_target = args.get("site", "")
        ok, reply, key = open_website(site_target)
        context.update_action("open_site", {"site": key or site_target}, reply)
        res_st = ActionStatus.UNCERTAIN if ok else ActionStatus.FAILED
        _record_tls_result(make_action_result("open_site", res_st, reply, evidence={"site": key or site_target, "dispatched": ok}, error="" if ok else "open_site_failed", target=key or site_target))
        speak(reply)

    elif intent == "search":
        platform = str(args.get("platform", "google")).lower()
        query = str(args.get("query", "")).strip() or ask_followup("What should I search for?", 8, 10)
        if not query:
            reply = "I did not get the search query."
            speak(reply)
            return reply

        if platform == "youtube" or not CONFIG.get("web_search_enabled", True):
            ok, reply = search_web(query, platform)
            context.update_action("search", {"query": query, "platform": platform}, reply)
            speak(reply)
            return reply

        def _research_ollama(msgs):
            diag = check_ollama_status(auto_start=False)
            if not diag.get("ok"):
                return ""
            import ollama
            resp = ollama.chat(model=diag["active_model"], messages=msgs, options={"temperature": 0.3, "num_predict": 320})
            return (resp.get("message") or {}).get("content", "").strip()

        res = research_and_answer(
            query,
            config=CONFIG,
            state_callback=set_vision_state,
            ollama_generator=_research_ollama,
        )
        if res.get("ok"):
            context.last_search_results = res.get("sources", [])
            context.update_action("search", {"query": query, "platform": platform}, res["full_response"])
            set_vision_state("response_ready", text=original_command, result=res["full_response"], hud_status="RESEARCH COMPLETE")
            speak(res["answer"])
            return res["full_response"]
        else:
            err_msg = res["answer"]
            set_vision_state("error", text=original_command, result=err_msg, error=res.get("error", ""), hud_status="SEARCH ERROR")
            speak(err_msg)
            return err_msg

    elif intent == "search_followup":
        idx = int(args.get("index", 1))
        results = getattr(context, "last_search_results", []) or []
        if not results or idx < 1 or idx > len(results):
            reply = "I do not have that search result stored, Sir."
            speak(reply)
            return reply
        item = results[idx - 1]
        excerpt = item.get("page_excerpt") or item.get("snippet") or "No excerpt available."
        reply = f"Result {idx}: {item['title']} ({item['domain']}). {excerpt}\nSource: {item['url']}"
        speak(f"Result {idx} is {item['title']} from {item['domain']}. {excerpt[:220]}")
        return reply

    elif intent == "open_search_source":
        idx = int(args.get("index", 0))
        q_hint = str(args.get("query", "")).lower()
        results = getattr(context, "last_search_results", []) or []
        chosen = None
        if 1 <= idx <= len(results):
            chosen = results[idx - 1]
        elif "doc" in q_hint or "official" in q_hint:
            for r in results:
                if any(k in (r.get("domain", "") + r.get("title", "")).lower() for k in ("docs.", "documentation", "official", "mediapipe", "python.org")):
                    chosen = r
                    break
        if chosen is None and results:
            chosen = results[0]
        if chosen and sanitize_url(chosen["url"]):
            webbrowser.open(chosen["url"])
            reply = f"Opening {chosen['title']} ({chosen['url']})."
            speak(f"Opening {chosen['title']}, Sir.")
            return reply
        reply = "I could not find a matching source link to open, Sir."
        speak(reply)
        return reply

    elif intent == "play_song":
        song = str(args.get("song", "")).strip()
        play_song(song)
        context.update_action("search", {"query": song, "platform": "youtube"}, f"Playing {song}")
        reply = f"Play request processed for {song}"

    # Files & Folders
    elif intent == "open_folder":
        folder_target = str(args.get("folder", "") or args.get("name", "")).strip()
        if not folder_target:
            folder_target = ask_followup("Which folder should I open?")
        if folder_target:
            ok, reply, path = open_folder(folder_target)
            context.update_action("open_folder", {"folder": folder_target}, reply)
            speak(reply)
        else:
            reply = "I did not get the folder name."
            speak(reply)

    elif intent == "list_files":
        folder_target = str(args.get("folder", "downloads")).strip()
        ok, reply, _ = list_files_in_folder(folder_target)
        context.update_action("list_files", {"folder": folder_target}, reply)
        speak(reply)

    elif intent == "find_files":
        q = str(args.get("query", "")).strip()
        if not q:
            q = ask_followup("Which file or notes should I look for?")
        if q:
            ok, reply, path = find_files_matching(q)
            speak(reply)
        else:
            reply = "I did not get the file name Sir."
            speak(reply)

    elif intent == "summarize_document":
        target = str(args.get("target", "pdf")).strip()
        ok, reply = summarize_local_document(target, summarizer_func=ask_local_ai)
        speak(reply)

    elif intent == "create_folder":
        name = str(args.get("name", "")).strip() or ask_followup("What should I name the folder?", 10, 12)
        if name:
            create_folder(name.lower().strip())
            reply = f"Folder creation processed for {name}"
        else:
            reply = "I did not get the folder name"
            speak(reply)

    # System Controls
    elif intent == "volume_up":
        ok, reply = control_volume("up")
        speak(reply)

    elif intent == "volume_down":
        ok, reply = control_volume("down")
        speak(reply)

    elif intent == "volume_set":
        ok, reply = control_volume("set", args.get("value"))
        speak(reply)

    elif intent == "volume_mute":
        ok, reply = control_volume("mute")
        speak(reply)

    elif intent == "volume_unmute":
        ok, reply = control_volume("unmute")
        speak(reply)

    elif intent == "volume":
        ok, reply = control_volume(args.get("mode", "up"), args.get("value"))
        speak(reply)

    elif intent == "brightness_up":
        ok, reply = adjust_brightness("up")
        speak(reply)

    elif intent == "brightness_down":
        ok, reply = adjust_brightness("down")
        speak(reply)

    elif intent == "brightness_set":
        ok, reply = adjust_brightness("set", args.get("value"))
        speak(reply)

    elif intent == "battery":
        reply = get_battery_info()
        speak(reply)

    elif intent == "performance":
        reply = get_performance_info()
        speak(reply)

    elif intent == "system_ram":
        reply = get_ram_info()
        speak(reply)

    elif intent == "list_running_apps":
        reply = get_running_apps()
        speak(reply)

    elif intent == "system_info":
        reply = get_system_summary()
        speak(reply)

    elif intent == "lock_workstation":
        ok, reply = lock_workstation()
        speak(reply)

    elif intent == "task_manager":
        ok, reply, _ = launch_application("taskmgr")
        speak(reply)

    elif intent == "settings":
        ok, reply, _ = launch_application("settings")
        speak(reply)

    # Sensitive System Operations (Requiring Confirmation)
    elif intent == "shutdown_request":
        context.set_confirmation("shutdown", {}, "Sir, are you sure you want to shut down your PC?")
        reply = "Sir, you have requested to shut down your computer. Are you sure you want to proceed? Please say yes or no."
        speak(reply)

    elif intent == "restart_request":
        context.set_confirmation("restart", {}, "Sir, are you sure you want to restart your PC?")
        reply = "Sir, you have requested to restart your computer. Are you sure you want to proceed? Please say yes or no."
        speak(reply)

    elif intent == "confirm_action":
        if args.get("proceed"):
            action = context.pending_confirmation.get("type") if context.pending_confirmation else None
            context.clear_confirmation()
            if action == "shutdown":
                ok, reply = execute_shutdown(restart=False)
                speak(reply)
            elif action == "restart":
                ok, reply = execute_shutdown(restart=True)
                speak(reply)
            else:
                reply = "Confirmed, action executed Sir."
                speak(reply)
        else:
            context.clear_confirmation()
            reply = "Operation cancelled Sir."
            speak(reply)

    # Screenshots & Media
    elif intent == "screenshot":
        ok, reply, path = capture_screenshot(SCREENSHOTS_DIR)
        speak(reply)

    elif intent == "take_photo":
        path = take_photo()
        reply = f"Photo captured and saved at {path}" if path else "Photo capture failed"
        speak(reply)

    # Holographic Interface
    elif intent == "interface":
        if str(args.get("action", "open")).lower() == "close":
            reply = "Interface closed" if close_interface() else "The interface is not running"
            speak(reply)
        elif interface_running():
            reply = "The interface is already running"
            speak(reply)
        else:
            reply = "Activating interface"
            speak(reply)
            open_interface()

    # WhatsApp Integration
    elif intent == "whatsapp_call":
        contact = args.get("contact", "")
        payload = prepare_whatsapp_call(contact)
        context.set_confirmation("whatsapp_call", payload, payload["prompt"])
        reply = payload["prompt"]
        speak(reply)

    elif intent == "whatsapp_message":
        contact = args.get("contact", "")
        msg = args.get("message", "")
        payload = prepare_whatsapp_message(contact, msg)
        context.set_confirmation("whatsapp_send_message", payload, payload["prompt"])
        reply = payload["prompt"]
        speak(reply)

    elif intent == "whatsapp_open_chat":
        contact = args.get("contact", "")
        ok, reply = open_whatsapp_chat(contact)
        speak(reply)

    # Personal Memory & Notes (Permanent SQLite + Legacy JSON backup)
    elif intent == "set_name":
        name = str(args.get("name", "")).strip().title()
        if name:
            db_save_memory("personal", "user_name", name)
            memory = load_memory()
            memory["name"] = name
            save_memory(memory)
            reply = f"Nice to meet you, {name}. I will remember that, Sir."
        else:
            reply = "Please tell me your name properly, Sir."
        speak(reply)

    elif intent == "get_name":
        name = db_get_memory("user_name", "personal") or load_memory().get("name", "").strip()
        reply = f"Your name is {name}, Sir." if name else "You have not told me your name yet, Sir."
        speak(reply)

    elif intent == "save_preference":
        pref = str(args.get("preference", "")).strip()
        is_upd = bool(args.get("is_update", False))
        if pref:
            p_low = pref.lower()
            if any(w in p_low for w in ("explanation", "explanations", "concise", "detailed", "simple", "brief")):
                pref_key = "explanation_style"
            elif "class main" in p_low or ("java" in p_low and "class" in p_low):
                pref_key = "java_class_style"
            elif any(w in p_low for w in ("python", "java", "c++", "javascript", "typescript", "rust", "go")):
                pref_key = "coding_language"
            elif any(w in p_low for w in ("format", "markdown", "bullet")):
                pref_key = "formatting_style"
            else:
                pref_key = "user_preference"
            ok, act = db_save_memory_detailed(
                "preference", pref_key, pref,
                reason="update" if is_upd else "explicit"
            )
            if act == "blocked":
                reply = "I cannot store sensitive credentials or private tokens in memory, Sir."
            elif not ok:
                reply = "I encountered a memory storage error while saving that preference, Sir."
            elif act == "updated":
                reply = f"Updated your preference, Sir: {pref}."
            elif act == "unchanged":
                reply = f"I already have that preference recorded, Sir: {pref}."
            else:
                reply = f"Understood Sir. I will remember that you prefer {pref}."
        else:
            reply = "Please state your preference clearly Sir."
        speak(reply)

    elif intent in ("save_memory_structured", "update_memory"):
        cat = str(args.get("category", "note")).strip().lower()
        key = str(args.get("key", "item")).strip().lower()
        val = str(args.get("value", "")).strip()
        reason = str(args.get("reason", "explicit")).strip()
        if val:
            ok, act = db_save_memory_detailed(cat, key, val, reason=reason)
            if act == "blocked":
                reply = "I cannot store sensitive credentials or private tokens in memory, Sir."
            elif not ok:
                reply = "I encountered a memory storage error, Sir."
            elif act == "updated":
                reply = f"Updated {key.replace('_', ' ')} to {val}, Sir."
            elif act == "unchanged":
                reply = f"I already have {key.replace('_', ' ')} recorded as {val}, Sir."
            else:
                reply = f"Understood Sir. Saved {key.replace('_', ' ')}: {val}."
        else:
            reply = "Please specify what you would like me to remember, Sir."
        speak(reply)

    elif intent == "recall_memory":
        query = str(args.get("query", "")).strip()
        try:
            matches = db_retrieve_relevant(query, limit=5)
        except Exception as e:
            print(f"[Memory Recall Error] {e}")
            matches = []
        if matches:
            parts = [f"{m['key'].replace('_', ' ')}: {m['value']}" for m in matches]
            reply = "From your persistent memory, Sir: " + "; ".join(parts) + "."
        else:
            reply = f"I do not have any stored memory matching '{query}', Sir."
        speak(reply)

    elif intent == "list_memories":
        all_mems = db_list_all_memories()
        if all_mems:
            items = [f"{m['category'].capitalize()} ({m['key']}): {m['value']}" for m in all_mems]
            reply = "Here is what I have recorded in permanent memory Sir: " + "; ".join(items)
        else:
            reply = "I currently have no stored personal memories recorded, Sir."
        speak(reply)

    elif intent == "forget_memory":
        query = str(args.get("query", "")).strip().lower()
        deleted = False
        if "name" in query:
            deleted = db_delete_memory("user_name", "personal")
            try:
                mem = load_memory()
                mem["name"] = ""
                save_memory(mem)
            except Exception:
                pass
        elif "explanation" in query:
            deleted = db_delete_memory("explanation_style", "preference")
            if not deleted:
                mems = db_search_memories("explanation")
                for m in mems:
                    if db_delete_memory(m["key"], m["category"]):
                        deleted = True
        elif "preference" in query:
            deleted = db_delete_memory("user_preference", "preference") or db_delete_memory("explanation_style", "preference")
        else:
            mems = db_search_memories(query)
            for m in mems:
                if db_delete_memory(m["key"], m["category"]):
                    deleted = True
            # Also clean matching legacy JSON notes if present
            try:
                mem = load_memory()
                orig_len = len(mem.get("notes", []))
                mem["notes"] = [n for n in mem.get("notes", []) if query not in n.lower()]
                if len(mem["notes"]) < orig_len:
                    save_memory(mem)
                    deleted = True
            except Exception:
                pass
        if deleted:
            reply = "I have removed that from my memory, Sir."
        else:
            reply = "I could not find a matching record to remove, Sir."
        speak(reply)

    elif intent == "add_note":
        note = str(args.get("note", "")).strip()
        if note:
            key = f"note_{abs(hash(note.lower())) % 1000000}"
            ok, act = db_save_memory_detailed("note", key, note, reason="explicit_note")
            if act == "blocked":
                reply = "I cannot store sensitive credentials or private tokens in memory, Sir."
            elif not ok:
                reply = "I encountered a memory storage error while saving that note, Sir."
            elif act == "unchanged":
                reply = "That note is already saved in memory, Sir."
            else:
                memory = load_memory()
                if note not in memory["notes"]:
                    memory["notes"].append(note)
                    save_memory(memory)
                reply = "Okay Sir, I saved that in memory"
        else:
            reply = "Please say something to remember"
        speak(reply)

    elif intent == "add_project_note":
        note = str(args.get("note", "")).strip()
        if note:
            key = f"project_note_{abs(hash(note.lower())) % 1000000}"
            ok, act = db_save_memory_detailed("project", key, note, reason="project_note")
            if act == "blocked":
                reply = "I cannot store sensitive credentials or private tokens in memory, Sir."
            elif not ok:
                reply = "I encountered a memory storage error while saving that project note, Sir."
            else:
                memory = load_memory()
                if "project_notes" not in memory:
                    memory["project_notes"] = []
                if f"[Project] {note}" not in memory["notes"]:
                    memory["project_notes"].append({"time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "note": note})
                    memory["notes"].append(f"[Project] {note}")
                    save_memory(memory)
                reply = f"Understood Sir. Saved to your project memory: {note}"
        else:
            reply = "Please say something to remember for the project Sir."
        speak(reply)

    elif intent == "show_notes":
        db_notes = [m["value"] for m in db_list_all_memories("note")]
        json_notes = load_memory().get("notes", [])
        notes = db_notes if db_notes else json_notes
        if notes:
            speak("Your saved notes are")
            for i, note in enumerate(notes, start=1):
                speak(f"Note {i}: {note}")
            reply = "Notes read: " + "; ".join(notes)
        else:
            reply = "You do not have any saved notes"
            speak(reply)

    elif intent == "clear_notes":
        for m in db_list_all_memories("note"):
            db_delete_memory(m["key"], "note", reason="clear_notes")
        memory = load_memory()
        memory["notes"] = []
        save_memory(memory)
        reply = "All your notes have been cleared"
        speak(reply)

    elif intent == "history":
        conversations = load_memory().get("last_conversation", [])
        if conversations:
            speak("Here are your last conversations. Check the terminal.")
            for item in conversations:
                print("-" * 50)
                print("Time:", item.get("time", "Unknown"))
                print("You:", item.get("user", ""))
                print("Vision:", item.get("vision", ""))
            reply = "Conversations shown"
        else:
            reply = "No previous conversation found"
            speak(reply)

    elif intent == "clear_memory":
        prompt_msg = "Are you sure you want to permanently clear all stored memories, Sir? Say yes to confirm or no to cancel."
        context.set_confirmation("clear_all_memory", {}, prompt_msg)
        reply = prompt_msg
        speak(reply)

    elif intent == "introduce":
        introduce_yourself()
        reply = "Introduction completed"

    # Window Management
    elif intent in ("window_minimize", "window_maximize", "window_restore"):
        action = intent.replace("window_", "")
        ok, reply = control_window(action)
        speak(reply)

    # Time & Date
    elif intent == "get_time":
        reply = f"The time is {datetime.now().strftime('%I:%M %p')} Sir."
        speak(reply)

    elif intent == "get_date":
        reply = f"Today is {datetime.now().strftime('%A, %B %d, %Y')} Sir."
        speak(reply)

    # Reminders
    elif intent == "add_reminder":
        task = args.get("task", "")
        delay = args.get("delay", 60.0)
        ok, reply = add_reminder(task, delay)
        speak(reply)

    elif intent == "list_reminders":
        ok, reply, _ = list_reminders()
        speak(reply)

    elif intent == "cancel_reminders":
        ok, reply = cancel_all_reminders()
        speak(reply)

    # Startup Management
    elif intent == "startup_enable":
        ok, reply = enable_startup()
        speak(reply)

    elif intent == "startup_disable":
        ok, reply = disable_startup()
        speak(reply)

    elif intent == "startup_status":
        reply = get_startup_status()
        speak(reply)

    # Speech Control & Barge-in / Stop
    elif intent == "tts_stop":
        if tts_manager.is_playing.is_set():
            trigger_barge_in()
            set_vision_state("interrupted")
            time.sleep(0.15)
            set_vision_state("listening")
            return ""
        else:
            reply = "Understood Sir. Entering standby mode. Say Hey Vision or clap twice to activate me."
            speak(reply)
            exit_active_mode()
            return reply

    elif intent == "tts_repeat":
        last = context.last_spoken_reply
        if last:
            speak(f"I said: {last}")
        else:
            speak("I haven't said anything yet Sir.")

    elif intent == "tts_continue":
        reply = "Continuing our previous conversation Sir."
        speak(reply)
        stream_conversational_response("Please continue your previous explanation from where you stopped.")

    elif intent == "dictation_start":
        dictation_active = True
        reply = "Dictation mode activated. Speak freely, and say stop dictation when finished."
        speak(reply)
        set_vision_state("dictation")

    elif intent == "dictation_stop":
        dictation_active = False
        reply = "Dictation mode ended Sir."
        speak(reply)
        set_vision_state("listening")

    elif intent == "tts_slower":
        VOICE_RATE = max(100, VOICE_RATE - 20)
        EDGE_RATE = "-22%"
        reply = "I will speak slower from now on Sir."
        speak(reply)

    elif intent == "tts_faster":
        VOICE_RATE = min(220, VOICE_RATE + 20)
        EDGE_RATE = "+0%"
        reply = "I will speak faster from now on Sir."
        speak(reply)

    elif intent == "tts_disable_speech":
        context.spoken_responses_enabled = False
        reply = "Silent mode enabled. Spoken voice responses are now muted."
        print("vision:", reply)
        set_vision_state("executing", result=reply)

    elif intent == "tts_enable_speech":
        context.spoken_responses_enabled = True
        reply = "Voice responses have been re-enabled Sir."
        speak(reply)

    elif intent == "set_sensitivity":
        lvl = args.get("level", "medium")
        CONFIG["clap_sensitivity"] = lvl
        reply = f"Clap detection sensitivity adjusted to {lvl} Sir."
        speak(reply)

    elif intent == "chess_new":
        cm = get_chess_manager()
        res = cm.start_new_game(user_color=args.get("user_color", "white"))
        if res.get("vision_opening_move"):
            reply = (
                f"New chess game started, Sir. You are playing {res['user_color'].title()} and I am playing {res['vision_color'].title()}. "
                f"I open with {res['vision_opening_move']}. It is now {res['turn'].title()}'s turn."
            )
        else:
            reply = (
                f"New chess game started, Sir. You are playing {res['user_color'].title()} and I am playing {res['vision_color'].title()}. "
                f"It is {res['turn'].title()}'s turn. Please make your opening move."
            )
        speak(reply)

    elif intent == "chess_move":
        cm = get_chess_manager()
        res = cm.apply_move(args.get("move", ""), auto_reply=True)
        if not res.get("ok"):
            reply = res.get("message", "Could not process that chess move, Sir.")
        else:
            parts = [f"Move recorded: {res['user_move_san']}."]
            if res.get("vision_move_san"):
                parts.append(f"I reply with {res['vision_move_san']}.")
            if res.get("game_over"):
                parts.append(f"Game over ({res.get('termination', 'finished')}), result {res.get('result', '*')}.")
            else:
                if res.get("in_check"):
                    parts.append("Check!")
                parts.append(f"It is {res['turn'].title()}'s turn.")
            reply = " ".join(parts)
        speak(reply)

    elif intent == "chess_status":
        cm = get_chess_manager()
        st = cm.get_status()
        if not st.get("active"):
            reply = st.get("message", "No active chess game, Sir.")
        else:
            chk = " You are in check." if st.get("in_check") else ""
            reply = (
                f"Chess game #{st['game_id']} is active. Turn: {st['turn']}.{chk} "
                f"Move history: {st['history_pgn']}"
            )
        speak(reply)

    elif intent == "chess_suggest":
        cm = get_chess_manager()
        sug = cm.suggest_move()
        if not sug.get("ok"):
            reply = sug.get("message", "Unable to suggest a move right now, Sir.")
        else:
            reply = f"For {sug['turn']} in the current position, I recommend {sug['suggested_san']} ({sug['suggested_uci']})."
        speak(reply)

    elif intent == "chess_end":
        cm = get_chess_manager()
        res = cm.end_game(reason="user_ended")
        reply = res.get("message", "Chess game ended, Sir.")
        speak(reply)

    elif intent == "enroll_voice":
        ad = getattr(audio_manager, "last_audio_data", None)
        if ad is None:
            reply = "Please speak a short sentence first so I can sample your voice, Sir."
        else:
            pcm16 = ad.get_raw_data(convert_rate=16000, convert_width=2)
            ok, msg = get_speaker_identifier().enroll_sample(pcm16, sample_rate=16000)
            reply = f"{msg} Note that voice recognition is for personalization only, Sir." if ok else msg
        speak(reply)

    elif intent == "youtube_open":
        q_yt = args.get("query", "")
        pref = args.get("prefer_channel", None)
        ok, reply, info = open_youtube_target(q_yt, prefer_channel=pref)
        if ok and info:
            context.update_action("open_site", {"site": "youtube"}, reply)
        speak(reply)

    elif intent == "media_control":
        ok, reply = control_media_playback(args.get("action", "play_pause"))
        speak(reply)

    elif intent == "email_connect":
        prov = args.get("provider", "gmail")
        client = get_outlook_client() if prov == "outlook" else get_gmail_client()
        res = client.authenticate()
        reply = res.get("message", "Authentication check complete.")
        speak(reply)

    elif intent == "email_unread":
        prov = args.get("provider", "gmail")
        client = get_outlook_client() if prov == "outlook" else get_gmail_client()
        res = client.get_unread_count()
        reply = res.get("message", "Could not check unread emails.")
        speak(reply)

    elif intent == "email_list":
        prov = args.get("provider", "gmail")
        q_em = args.get("query", "")
        client = get_outlook_client() if prov == "outlook" else get_gmail_client()
        res = client.list_recent_emails(query=q_em, limit=5)
        if not res.get("ok"):
            reply = res.get("message", "Could not retrieve emails.")
        elif not res.get("emails"):
            reply = res.get("message", "No matching emails found.")
        else:
            lines = [f"{i+1}. From {e['from']}: {e['subject']}" for i, e in enumerate(res["emails"])]
            reply = f"{res['message']} " + " | ".join(lines)
        speak(reply)

    elif intent == "email_draft":
        prov = args.get("provider", "gmail")
        client = get_outlook_client() if prov == "outlook" else get_gmail_client()
        res = client.create_draft(args.get("to", ""), args.get("subject", ""), args.get("body", ""))
        reply = res.get("message", "Could not create email draft.")
        speak(reply)

    elif intent == "email_send_request":
        prov = args.get("provider", "gmail")
        client = get_outlook_client() if prov == "outlook" else get_gmail_client()
        prep = client.prepare_send_email(args.get("to", ""), args.get("subject", ""), args.get("body", ""))
        context.set_confirmation(prep["action"], prep, prep["prompt"])
        reply = prep["prompt"]
        speak(reply)

    elif intent == "recent_files":
        ok, reply, _ = get_recently_modified_files(args.get("folder", "project"), limit=5)
        speak(reply)

    elif intent == "task_cancel":
        ok, reply = get_task_planner().cancel_active()
        speak(reply)

    elif intent == "task_pause":
        ok, reply = get_task_planner().pause_active()
        speak(reply)

    elif intent == "task_resume":
        planner = get_task_planner()
        if planner.paused_task:
            res = planner.execute_plan(
                planner.paused_task.goal,
                context,
                lambda i, a, c: execute_intent(i, a, c),
                state_callback=set_vision_state,
                task_run=planner.paused_task,
            )
            reply = res.get("summary", "Task resumed.")
        else:
            reply = "There is no paused multi-step task to resume, Sir."
        speak(reply)

    elif intent == "sleep":
        reply = "Understood Sir. Entering standby mode. Say Hey Vision or clap twice to wake me up."
        speak(reply)
        exit_active_mode()

    elif intent == "stop":
        reply = "Shutting down. Goodbye Sir"
        speak(reply)
        save_conversation(original_command, reply)
        shutdown_app()
        return reply

    return reply


def process_command(command, input_method="voice", request_id=""):
    original = command.strip()
    if not original:
        return
    try:
        # 1. Resolve pending confirmations (or detect genuine monotonic expiration)
        if not context.has_pending_confirmation():
            exp_conf = context.consume_expired_confirmation()
            if exp_conf is not None:
                planner = get_task_planner()
                if planner.paused_task and planner.paused_task.pending_step_index is not None:
                    planner.complete_pending_confirmation(
                        approved=False, ok=False, message="Confirmation timed out.", status="timeout"
                    )
                log_audit_event("confirm_timeout", actor=input_method, target=str(exp_conf.get("type")), status="timeout")
                timeout_msg = "Your previous confirmation request timed out, Sir. Please issue the command again if you still want to proceed."
                set_vision_state("response_ready", text=original, result=timeout_msg, request_id=request_id, hud_status="RESPONSE READY")
                speak(timeout_msg)
                return
        else:
            ans = original.lower().strip(" .!?,")
            if ans in ("yes", "confirm", "proceed", "sure", "do it", "yeah", "yep", "haan", "theek hai"):
                conf = context.pending_confirmation
                act = conf.get("type")
                args = conf.get("args", {})
                context.clear_confirmation()

                _conf_intent_map = {
                    "whatsapp_call": "whatsapp_call",
                    "whatsapp_send_message": "whatsapp_message",
                    "shutdown": "shutdown_request",
                    "restart": "restart_request",
                    "gmail_send": "email_send_request",
                    "outlook_send": "email_send_request",
                    "clear_all_memory": "clear_memory",
                }
                perm_intent = _conf_intent_map.get(act, "")
                allowed, perm_msg, _ = check_permission(perm_intent, args if isinstance(args, dict) else {}, raw_text=original)
                if not allowed:
                    log_audit_event("confirm_revalidation", actor=input_method, target=str(act), status="blocked", details={"error": perm_msg})
                    get_task_planner().complete_pending_confirmation(approved=True, ok=False, message=perm_msg, status="failed")
                    set_vision_state("error", text=original, result=perm_msg, request_id=request_id, hud_status="BLOCKED")
                    speak(perm_msg)
                    return

                ok_exec, msg_exec, st_exec = False, "", "failed"
                if act == "whatsapp_call":
                    ok_exec, msg_exec = execute_whatsapp_call(args.get("contact", ""), args.get("phone"))
                    st_exec = "completed" if ok_exec else "failed"
                elif act == "whatsapp_send_message":
                    ok_exec, msg_exec = execute_whatsapp_message(args.get("contact", ""), args.get("message", ""), args.get("phone"))
                    st_exec = "completed" if ok_exec else "failed"
                elif act in ("shutdown", "restart"):
                    ok_exec, msg_exec = execute_shutdown(restart=(act == "restart"))
                    st_exec = "completed" if ok_exec else "failed"
                elif act == "gmail_send":
                    res = get_gmail_client().execute_send_email(args.get("to", ""), args.get("subject", ""), args.get("body", ""))
                    ok_exec = bool(res.get("ok"))
                    msg_exec = res.get("message", "Gmail send processed.")
                    st_exec = "completed" if ok_exec else ("uncertain" if res.get("status") == "network_error" else "failed")
                elif act == "outlook_send":
                    res = get_outlook_client().execute_send_email(args.get("to", ""), args.get("subject", ""), args.get("body", ""))
                    ok_exec = bool(res.get("ok"))
                    msg_exec = res.get("message", "Outlook send processed.")
                    st_exec = "completed" if ok_exec else ("uncertain" if res.get("status") == "network_error" else "failed")
                elif act == "clear_all_memory":
                    cleared_cnt = db_clear_all_memories(reason="user_confirmed_clear_all")
                    mem = load_memory()
                    mem["name"] = ""
                    mem["notes"] = []
                    mem["project_notes"] = []
                    save_memory(mem)
                    ok_exec = True
                    msg_exec = f"All persistent memories ({cleared_cnt} records) have been cleared consistently, Sir."
                    st_exec = "completed"

                log_audit_event("confirm_execute", actor=input_method, target=str(act), status=st_exec)
                get_task_planner().complete_pending_confirmation(approved=True, ok=ok_exec, message=msg_exec, status=st_exec)
                hud_st = "RESPONSE READY" if ok_exec else "ERROR"
                set_vision_state("response_ready" if ok_exec else "error", text=original, result=msg_exec, request_id=request_id, hud_status=hud_st)
                speak(msg_exec)
                return
            elif ans in ("no", "cancel", "stop", "abort", "nah", "mat karo"):
                context.clear_confirmation()
                get_task_planner().complete_pending_confirmation(approved=False, ok=False, message="Operation cancelled, Sir.", status="cancelled")
                set_vision_state("response_ready", text=original, result="Operation cancelled, Sir.", request_id=request_id, hud_status="RESPONSE READY")
                speak("Operation cancelled, Sir.")
                return

        # 2. Conversational Continuity: augment short follow-up phrases with active dialogue topic
        augmented = context.augment_followup_query(original)
        if augmented != original:
            print(f"[Context Continuity] Augmented '{original}' -> '{augmented}'")
            original = augmented

        set_vision_state("processing", text=original, request_id=request_id, hud_status="PROCESSING")
        db_append_turn("user", original, input_method=input_method)

        # 3. Multi-step Autonomous Task Execution (for compound commands)
        if is_multistep_request(original):
            allowed, perm_msg, _ = check_permission("task_plan", {}, raw_text=original)
            if not allowed:
                set_vision_state("error", text=original, result=perm_msg, request_id=request_id, hud_status="BLOCKED")
                speak(perm_msg)
                return
            log_audit_event("task_plan_start", actor=input_method, target=original, status="started")
            plan_res = get_task_planner().execute_plan(
                original,
                context,
                lambda i, a, c: execute_intent_result(i, a, c).to_dict(),
                state_callback=set_vision_state,
            )
            reply_str = str(plan_res.get("summary") or "Task completed.")
            context.add_turn(original, reply_str, "task_plan")
            save_conversation(original, reply_str)
            db_append_turn("assistant", reply_str, input_method=input_method, intent="task_plan")
            set_vision_state("response_ready", text=original, result=reply_str, request_id=request_id, hud_status="RESPONSE READY")
            speak(reply_str)
            return

        # Fast Deterministic & Contextual Pattern Matching
        intent, args = match_deterministic_intent(original, context)

        # Default fallback to conversational AI (Chatbot Mode)
        if intent is None or intent == "chat":
            intent, args = "chat", {}

        allowed, perm_msg, req_conf = check_permission(intent, args, raw_text=original)
        if not allowed:
            set_vision_state("error", text=original, result=perm_msg, request_id=request_id, hud_status="BLOCKED")
            speak(perm_msg)
            return

        if intent != "chat":
            log_audit_event(intent, actor=input_method, target=original, status="allowed", requires_confirmation=req_conf)

        print(f"[Routed Intent] {intent} -> {args}")

        if intent == "chat":
            was_interrupted, reply = stream_conversational_response(original, request_id=request_id)
            if reply:
                db_append_turn("assistant", reply, input_method=input_method, intent="chat")
        else:
            act_res = execute_intent_result(intent, args, original)
            reply_str = act_res.message
            act_status = act_res.status
            err_detail = act_res.error
            if reply_str:
                context.add_turn(original, reply_str, intent)
                save_conversation(original, reply_str)
                db_append_turn("assistant", reply_str, input_method=input_method, intent=intent)
                is_err = (act_status == "FAILED")
                hud_st = (
                    "ACTION FAILED" if is_err else
                    ("RESEARCH COMPLETE" if intent == "search" else
                     ("ACTION UNCERTAIN" if act_status == "UNCERTAIN" else
                      ("CONFIRMATION REQUIRED" if act_status == "STARTED" else "RESPONSE READY")))
                )
                state_name = "error" if is_err else ("interrupted" if tts_manager.cancel_event.is_set() else "response_ready")
                set_vision_state(
                    state_name,
                    text=original,
                    result=reply_str,
                    error=err_detail if is_err else "",
                    request_id=request_id,
                    tts_error=tts_manager.last_error,
                    hud_status=hud_st,
                )

    except SystemExit:
        raise
    except Exception as e:
        print("Command execution error:", e)
        set_vision_state("error", text=original, result=str(e), error=str(e), request_id=request_id, hud_status="ERROR")
        speak("I encountered an error processing that command Sir.")


# ==================== HUD TEXT INPUT QUEUE POLLER ==================== #
_last_user_query_id = None
_hud_command_queue: "queue.Queue[Tuple[str, str, str, Optional[threading.Event]]]" = queue.Queue()
_hud_worker_started = False
_hud_worker_lock = threading.Lock()
_voice_seq = 0
_last_voice_text = ""
_last_voice_ts = 0.0


def _command_worker_loop():
    """Single sequential worker for HUD text and voice requests to prevent concurrent state/TTS races."""
    while True:
        item = _hud_command_queue.get()
        if len(item) == 4:
            qid, qtext, method, done_evt = item
        else:
            qid, qtext, method = item
            done_evt = None
        try:
            process_command(qtext, input_method=method, request_id=qid)
        except SystemExit:
            if done_evt:
                done_evt.set()
            raise
        except Exception as e:
            print(f"[HUD Worker Error] Request {qid} failed: {e}")
            set_vision_state("error", text=qtext, result=str(e), error=str(e), request_id=qid, hud_status="ERROR")
        finally:
            if done_evt:
                done_evt.set()
            _hud_command_queue.task_done()


def submit_voice_command(text: str, timeout: float = 30.0) -> str:
    """
    Route recognized speech through the exact same Phase 1 serialized command queue & request_id pipeline.
    Guards against duplicate back-to-back submissions.
    """
    global _voice_seq, _last_voice_text, _last_voice_ts
    cleaned = (text or "").strip()
    if not cleaned:
        return ""
    norm = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", "", cleaned.lower())).strip()
    now = time.time()
    last_norm = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", "", _last_voice_text.lower())).strip()
    if norm and norm == last_norm and (now - _last_voice_ts) < 1.8:
        return ""
    _last_voice_text = cleaned
    _last_voice_ts = now

    _ensure_hud_worker_started()
    _voice_seq += 1
    qid = f"voice_{int(now * 1000)}_{_voice_seq:06d}"
    done_evt = threading.Event()
    _hud_command_queue.put((qid, cleaned, "voice", done_evt))
    done_evt.wait(timeout=timeout)
    return qid


def _ensure_hud_worker_started():
    global _hud_worker_started
    with _hud_worker_lock:
        if not _hud_worker_started:
            threading.Thread(target=_command_worker_loop, name="HUDCommandWorker", daemon=True).start()
            _hud_worker_started = True


def _handle_hud_control_action(qtext: str):
    if qtext == "__ACTIVATE_VOICE__":
        print("[HUD Button] Talk clicked -> Activating voice mode")
        threading.Thread(target=on_double_clap_detected, daemon=True).start()
        return True
    if qtext == "__EXIT_VISION__":
        print("[HUD] Window closed or Esc pressed -> Shutting down VISION cleanly...")
        threading.Thread(target=shutdown_app, daemon=True).start()
        return True
    if qtext == "__STOP__":
        print("[HUD Button] Stop clicked -> Triggering immediate emergency barge-in stop")
        try:
            tts_manager.trigger_barge_in()
        except Exception:
            pass
        try:
            get_task_planner().cancel_active()
            context.clear_confirmation()
        except Exception:
            pass
        set_vision_state("interrupted", mic_state="INTERRUPTED", preserve_result=True)
        try:
            flag_p = os.path.join(tempfile.gettempdir(), "vision_interrupt.flag")
            with open(flag_p, "w", encoding="utf-8") as ff:
                ff.write("1")
        except Exception:
            pass
        return True
    return False


def user_query_poller(requests_dir: Optional[str] = None, legacy_query_file: Optional[str] = None):
    """Poll data/requests/*.json (atomic per-request queue) and legacy data/user_query.json."""
    global _last_user_query_id
    req_dir = requests_dir or os.path.join(SCRIPT_DIR, "data", "requests")
    query_file = legacy_query_file or os.path.join(SCRIPT_DIR, "data", "user_query.json")
    os.makedirs(req_dir, exist_ok=True)
    os.makedirs(RESPONSES_DIR, exist_ok=True)
    _ensure_hud_worker_started()

    # Ignore stale leftover files from prior sessions so backend restarts never replay old commands
    startup_ts = time.time()
    for dpath in (req_dir, RESPONSES_DIR):
        for fname in os.listdir(dpath):
            if fname.endswith(".json"):
                fpath = os.path.join(dpath, fname)
                try:
                    os.remove(fpath)
                except Exception as e:
                    print(f"[HUD Poller] Could not clear stale queue file {fname}: {e}")
    if os.path.isfile(query_file):
        try:
            with open(query_file, "r", encoding="utf-8") as f:
                stale_data = json.load(f)
            _last_user_query_id = stale_data.get("query_id")
        except Exception:
            pass

    while True:
        try:
            # 1. Process atomic per-request queue directory in chronological order
            req_files = sorted(f for f in os.listdir(req_dir) if f.endswith(".json"))
            for fname in req_files:
                fpath = os.path.join(req_dir, fname)
                try:
                    with open(fpath, "r", encoding="utf-8") as f:
                        data = json.load(f)
                except Exception as e:
                    print(f"[HUD Poller Error] Failed reading {fname}: {e}")
                    data = None
                try:
                    os.remove(fpath)
                except Exception as e:
                    print(f"[HUD Poller Error] Failed removing {fname}: {e}")

                if not isinstance(data, dict):
                    continue
                qid = str(data.get("query_id") or data.get("request_id") or "")
                qtext = str(data.get("text", "")).strip()
                method = str(data.get("input_method", "text"))
                if qid and qtext:
                    if _handle_hud_control_action(qtext):
                        continue
                    print(f"\n[HUD Text Input] Queued ({qid}): '{qtext}'")
                    if _hud_command_queue.empty():
                        set_vision_state("processing", text=qtext, request_id=qid, hud_status="PROCESSING")
                    _hud_command_queue.put((qid, qtext, method))

            # 2. Backward-compatible single-file mailbox (for HUD buttons or legacy callers)
            if os.path.isfile(query_file):
                try:
                    with open(query_file, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    qid = str(data.get("query_id") or "")
                    qtext = str(data.get("text", "")).strip()
                    method = str(data.get("input_method", "text"))
                    ts = float(data.get("timestamp", 0) or 0)
                    if qid and qid != _last_user_query_id and qtext and ts >= (startup_ts - 1.0):
                        _last_user_query_id = qid
                        if not _handle_hud_control_action(qtext):
                            print(f"\n[HUD Text Input] Queued ({qid}): '{qtext}'")
                            if _hud_command_queue.empty():
                                set_vision_state("processing", text=qtext, request_id=qid, hud_status="PROCESSING")
                            _hud_command_queue.put((qid, qtext, method))
                except Exception as e:
                    print(f"[HUD Poller Error] Legacy mailbox read failed: {e}")
        except Exception as e:
            print(f"[HUD Poller Error] Unexpected loop error: {e}")
        time.sleep(0.05)


# ==================== CONTINUOUS CLAP & ACTIVATION ENGINE ==================== #
clap_detector: Optional[ClapDetector] = None
activation_trigger_event = threading.Event()


def on_double_clap_detected():
    """Fired immediately when a valid double-clap pattern is recognized."""
    print("\n[Clap Detector] DOUBLE CLAP DETECTED! Activating Vision...")
    set_vision_state("clap_detected")
    play_activation_chime()
    activation_trigger_event.set()


def keyboard_activation_listener():
    """Non-blocking keyboard activation listener: Press ENTER, SPACE, or any key to wake VISION immediately."""
    try:
        if sys.platform.startswith("win"):
            import msvcrt
            while True:
                if not conversation_mode and msvcrt.kbhit():
                    ch = msvcrt.getch()
                    print("\n[Manual Activation] Keyboard key detected! Activating Vision...")
                    on_double_clap_detected()
                time.sleep(0.04)
        else:
            import select
            while True:
                if not conversation_mode and sys.stdin in select.select([sys.stdin], [], [], 0.1)[0]:
                    sys.stdin.readline()
                    print("\n[Manual Activation] Keyboard key detected! Activating Vision...")
                    on_double_clap_detected()
                time.sleep(0.04)
    except Exception:
        pass


def wake_word_background_listener():
    """Continuous background listener that detects wake phrases ('Vision', 'Hey Vision', 'Jarvis') while in standby."""
    while True:
        try:
            if get_vision_state() == "monitoring":
                phrase = listen_for_wake_word()
                if phrase and is_wake_phrase(phrase):
                    print(f"\n[Voice Activation] Wake phrase recognized: '{phrase}'")
                    set_vision_state("wake_word_detected")
                    play_activation_chime()
                    activation_trigger_event.set()
        except Exception:
            pass
        time.sleep(0.15)


def start_vision():
    global clap_detector

    # Asynchronously initialize local offline Whisper speech model (Zero startup block)
    init_whisper_async()

    # Asynchronously ensure local Ollama service is warm and ready
    threading.Thread(target=start_ollama_service, name="OllamaStarter", daemon=True).start()

    # Asynchronously calibrate microphone
    threading.Thread(target=calibrate_microphone_once, daemon=True).start()

    # Start HUD text input query poller for unified voice + text pipeline
    threading.Thread(target=user_query_poller, name="HUDQueryPoller", daemon=True).start()

    # Start unified single-owner standby monitor (double-clap + energy-gated wake-word)
    clap_detector = audio_manager.clap_detector
    audio_manager.start_standby_monitor()

    # Start non-blocking keyboard listener thread
    threading.Thread(target=keyboard_activation_listener, daemon=True).start()

    # Immediately show holographic interface HUD on startup unless --background/--standby is passed
    bg_mode = "--background" in sys.argv or "--standby" in sys.argv
    if not bg_mode:
        open_interface()

    first_boot = not bg_mode
    print("\n" + "=" * 60)
    print(">> VISION AI ACTIVE // READY FOR VOICE & TEXT INPUT <<")
    print("   (Say 'Vision', double-clap, or press ENTER/SPACE to activate voice)")
    print("   (Type directly in holographic HUD input bar anytime)")
    print("=" * 60 + "\n")

    if bg_mode:
        set_vision_state("monitoring", "VISION STANDBY // DOUBLE-CLAP OR SAY VISION", "", mic_state="CLAP DETECTION ACTIVE")

    while True:
        try:
            if first_boot:
                first_boot = False
                audio_manager.pause_standby()
                set_vision_state("activating", mic_state="MIC INITIALIZING")
                time.sleep(0.15)
                open_interface()
                speak(f"{time_greeting()} Sir. Vision online. All systems running at optimal performance. What is the plan?")
                enter_active_mode()
                run_active_listening_loop()
            else:
                audio_manager.resume_standby()

                # Wait for double-clap, wake word, or HUD/keyboard activation
                while True:
                    if activation_trigger_event.wait(timeout=0.3):
                        activation_trigger_event.clear()
                        break

                # Transition from Standby to Active Listening
                audio_manager.pause_standby()

                set_vision_state("activating", mic_state="MIC INITIALIZING")
                time.sleep(0.15)
                open_interface()
                speak("Yes Sir. I am listening.")
                enter_active_mode()
                run_active_listening_loop()

        except SystemExit:
            break
        except Exception as e:
            print("Main loop recovery warning:", e)
            reset_audio_pipeline(f"main loop recovery: {e}")
            time.sleep(0.5)


def main():
    logger = setup_logging(level_name=CONFIG.get("log_level", "INFO"))
    logger.info("VISION starting up from %s (portable=%s)", SCRIPT_DIR, os.environ.get("VISION_PORTABLE") == "1")
    deps = validate_dependencies()
    if not deps["ok"]:
        logger.warning("Missing required dependencies: %s", deps["missing_required"])

    # 1. Enforce single-instance execution
    if not acquire_instance_lock():
        logger.info("Another VISION instance is already running. Exiting cleanly.")
        print("[VISION AI] Another instance is already running in the background. Exiting cleanly.")
        return

    try:
        # 2. Launch holographic interface unless --background / --standby is supplied
        bg_mode = "--background" in sys.argv or "--standby" in sys.argv
        if not bg_mode:
            open_interface()
            set_vision_state("standby", "VISION ONLINE // STANDBY", "")
        else:
            logger.info("Starting in background standby mode (HUD suppressed until activation).")
            set_vision_state("monitoring", "VISION STANDBY // DOUBLE-CLAP OR SAY VISION", "", mic_state="CLAP DETECTION ACTIVE")

        # 3. Start background voice reminders scheduler
        start_reminder_scheduler(notify_callback=speak)

        # 4. Enter always-active main engine
        start_vision()
    except (SystemExit, KeyboardInterrupt):
        pass
    finally:
        if clap_detector:
            clap_detector.stop()
        release_instance_lock()
        shutdown_app()


if __name__ == "__main__":
    main()
