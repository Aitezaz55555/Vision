"""
VISION AI - Centralized Logging, Dependency Validation & Read-Only Diagnostics
Provides rotating timestamped logs in data/logs/vision.log with sensitive-data redaction,
unhandled-exception hooks, and a standalone diagnostic runner.
"""

import importlib
import json
import logging
import logging.handlers
import os
from pathlib import Path
import re
import sqlite3
import sys
import threading
import urllib.request
from typing import Any, Dict, List, Optional


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
LOG_DIR = DATA_DIR / "logs"
LOG_FILE = LOG_DIR / "vision.log"

_REDACT_RE = re.compile(
    r"((?:password|passwd|pwd|api[_-]?key|secret[_-]?key|token|bearer)\s*[:=]\s*)\S+|(\bsk-[A-Za-z0-9]{16,}\b)",
    re.IGNORECASE,
)

_LOGGER_INITIALIZED = False


class _RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
            redacted = _REDACT_RE.sub(lambda m: (m.group(1) + "[REDACTED]") if m.group(1) else "[REDACTED_KEY]", msg)
            if redacted != msg:
                record.msg = redacted
                record.args = ()
        except Exception:
            pass
        return True


def setup_logging(log_dir: Optional[Path] = None, level_name: str = "INFO") -> logging.Logger:
    """Configure rotating file + console logging safely."""
    global _LOGGER_INITIALIZED
    target_dir = Path(log_dir) if log_dir else LOG_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    target_file = target_dir / "vision.log"

    logger = logging.getLogger("vision")
    level = getattr(logging, str(level_name).upper(), logging.INFO)
    logger.setLevel(level)

    if not _LOGGER_INITIALIZED:
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] [%(threadName)s] %(message)s")
        file_handler = logging.handlers.RotatingFileHandler(
            str(target_file), maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        file_handler.setFormatter(fmt)
        file_handler.addFilter(_RedactingFilter())
        logger.addHandler(file_handler)

        if sys.stdout is not None:
            stream_handler = logging.StreamHandler(sys.stdout)
            stream_handler.setFormatter(fmt)
            stream_handler.addFilter(_RedactingFilter())
            logger.addHandler(stream_handler)

        def _sys_excepthook(exc_type, exc_val, exc_tb):
            if issubclass(exc_type, (KeyboardInterrupt, SystemExit)):
                return
            logger.critical("Unhandled main-thread exception", exc_info=(exc_type, exc_val, exc_tb))

        def _thread_excepthook(args):
            if issubclass(args.exc_type, SystemExit):
                return
            logger.error(
                "Unhandled background thread exception in %s",
                getattr(args.thread, "name", "unknown"),
                exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
            )

        sys.excepthook = _sys_excepthook
        threading.excepthook = _thread_excepthook
        _LOGGER_INITIALIZED = True

    return logger


def get_logger(name: str = "vision") -> logging.Logger:
    return logging.getLogger(name)


REQUIRED_PACKAGES = [
    ("speech_recognition", "SpeechRecognition"),
    ("pyaudio", "PyAudio"),
    ("cv2", "opencv-python"),
    ("numpy", "numpy"),
    ("ollama", "ollama"),
    ("edge_tts", "edge-tts"),
    ("pygame", "pygame"),
    ("psutil", "psutil"),
    ("mediapipe", "mediapipe"),
]

OPTIONAL_PACKAGES = [
    ("faster_whisper", "faster-whisper (optional offline STT)"),
    ("win32com.client", "pywin32 (Windows SAPI / shortcuts)"),
]


def validate_dependencies() -> Dict[str, Any]:
    """Validate installed Python dependencies without modifying environment."""
    present: Dict[str, str] = {}
    missing_required: List[str] = []
    missing_optional: List[str] = []

    for mod_name, pkg_label in REQUIRED_PACKAGES:
        try:
            mod = importlib.import_module(mod_name)
            present[pkg_label] = getattr(mod, "__version__", "installed")
        except Exception as e:
            missing_required.append(f"{pkg_label} ({e})")

    for mod_name, pkg_label in OPTIONAL_PACKAGES:
        try:
            mod = importlib.import_module(mod_name)
            present[pkg_label] = getattr(mod, "__version__", "installed")
        except Exception:
            missing_optional.append(pkg_label)

    return {
        "ok": len(missing_required) == 0,
        "present": present,
        "missing_required": missing_required,
        "missing_optional": missing_optional,
    }


def run_diagnostics(check_hardware: bool = False) -> Dict[str, Any]:
    """Read-only diagnostic check of environment, config, Ollama, DB, and optionally audio/camera."""
    cfg_path = PROJECT_ROOT / "vision_config.json"
    cfg: Dict[str, Any] = {}
    if cfg_path.is_file():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            cfg = {}

    deps = validate_dependencies()

    # Ollama probe
    ollama_url = str(cfg.get("ollama_api_url", "http://127.0.0.1:11434")).rstrip("/")
    ollama_ok = False
    ollama_models: List[str] = []
    ollama_err = ""
    try:
        req = urllib.request.Request(f"{ollama_url}/api/tags", headers={"User-Agent": "VISION-Diag"})
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            ollama_models = [m.get("name", "") for m in data.get("models", [])]
            ollama_ok = True
    except Exception as e:
        ollama_err = str(e)

    # SQLite DB read-only integrity check
    db_path = DATA_DIR / "vision_memory.db"
    db_ok = False
    if db_path.is_file():
        try:
            # Build a proper file URI so spaces, #, and other URI-sensitive
            # characters in Windows user/profile paths do not break SQLite.
            db_uri = db_path.resolve().as_uri() + "?mode=ro"
            conn = sqlite3.connect(db_uri, uri=True, timeout=2.0)
            chk = conn.execute("PRAGMA integrity_check;").fetchone()
            db_ok = bool(chk and chk[0] == "ok")
            conn.close()
        except Exception:
            db_ok = False

    report: Dict[str, Any] = {
        "project_root": str(PROJECT_ROOT),
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "portable_mode": os.environ.get("VISION_PORTABLE") == "1" or bool(cfg.get("portable_mode")),
        "config_exists": cfg_path.is_file(),
        "dependencies": deps,
        "ollama": {"ok": ollama_ok, "models": ollama_models, "error": ollama_err},
        "memory_db_ok": db_ok,
        "log_file": str(LOG_FILE),
    }

    if check_hardware:
        try:
            import pyaudio
            pa = pyaudio.PyAudio()
            in_devs = [pa.get_device_info_by_index(i).get("name") for i in range(pa.get_device_count()) if pa.get_device_info_by_index(i).get("maxInputChannels", 0) > 0]
            pa.terminate()
            report["microphones"] = in_devs
        except Exception as e:
            report["microphones_error"] = str(e)

        try:
            import cv2
            cap = cv2.VideoCapture(0, cv2.CAP_DSHOW if sys.platform.startswith("win") else cv2.CAP_ANY)
            cam_ok = cap.isOpened()
            cap.release()
            report["webcam_ok"] = cam_ok
        except Exception as e:
            report["webcam_error"] = str(e)

    return report


if __name__ == "__main__":
    print(json.dumps(run_diagnostics(check_hardware="--hardware" in sys.argv), indent=2))
