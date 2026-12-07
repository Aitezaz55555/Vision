"""
VISION AI - Unified Audio Input & Microphone Ownership Manager
Enforces single-owner microphone access across:
1. Standby monitoring (unified 16kHz stream shared by ClapDetector + energy-gated Wake-Word detection)
2. Active speech capture & STT transcription
3. Clean pause/resume, device fallback, disconnect recovery, and shutdown cleanup
"""

import re
import threading
import time
from typing import Optional, Callable, Dict, Any, List

import pyaudio
import speech_recognition as sr

from modules.clap import ClapDetector
from modules.stt import (
    get_shared_pyaudio,
    terminate_shared_pyaudio,
    get_default_device_index,
    invalidate_device_cache,
    list_input_devices,
    PersistentMicrophone,
    transcribe_audio_detailed,
    configure_audio_recognizer,
)

DEFAULT_WAKE_PHRASES = ("hey vision", "hey visions", "a vision", "hey vishon", "hey vizhan", "vision", "jarvis")


def is_wake_phrase(text: str, wake_phrases=DEFAULT_WAKE_PHRASES) -> bool:
    if not text:
        return False
    t = re.sub(r"\s+", " ", re.sub(r"[^a-z ]", " ", text.lower())).strip()
    if t in ("vision", "hey vision", "jarvis"):
        return True
    return any(re.search(rf"\b{re.escape(p)}\b", t) for p in wake_phrases if p != "vision") or bool(re.search(r"^(?:hey\s+|ok\s+|okay\s+|hi\s+)?vision\b", t))


class AudioInputManager:
    """
    Centralizes microphone ownership so only ONE PyAudio input stream is open at any time.
    """

    def __init__(
        self,
        config: Optional[Dict[str, Any]] = None,
        audio_lock: Optional[threading.RLock] = None,
        state_callback: Optional[Callable[..., None]] = None,
        on_double_clap: Optional[Callable[[], None]] = None,
        on_wake_word: Optional[Callable[[str], None]] = None,
    ):
        self.config = config or {}
        self.audio_lock = audio_lock or threading.RLock()
        self.state_callback = state_callback
        self.on_double_clap = on_double_clap
        self.on_wake_word = on_wake_word

        self.sample_rate = 16000
        self.channels = 1
        self.chunk = 512  # ~32ms at 16kHz
        self.format = pyaudio.paInt16

        self.recognizer = configure_audio_recognizer(sr.Recognizer(), self.config)
        self.clap_detector = ClapDetector(
            device_index=self.config.get("microphone_device_index"),
            sensitivity=self.config.get("clap_sensitivity", "medium"),
            diagnostic_mode=self.config.get("debug_audio_meter", False),
            on_double_clap=self._handle_double_clap,
            sample_rate=self.sample_rate,
            chunk_size=self.chunk,
        )

        self._running = False
        self._standby_enabled = False
        self._active_mode = False
        self._stream: Optional[pyaudio.Stream] = None
        self._stream_lock = threading.RLock()
        self._standby_thread: Optional[threading.Thread] = None
        self._wake_lock = threading.Lock()
        self._calibration_lock = threading.Lock()
        self._last_calibration_time: float = 0.0
        self._calibration_interval: float = float(self.config.get("calibration_interval_sec", 300.0))
        self._last_wake_check_time: float = 0.0
        self._last_mic_error = ""
        self._active_device_index: Optional[int] = None
        self._active_device_name: str = ""
        self.last_audio_data: Optional[sr.AudioData] = None
        self.last_speaker_info: Dict[str, Any] = {"status": "unenrolled", "is_owner": None, "similarity": 0.0, "is_security_auth": False}

    def get_mic_health(self) -> Dict[str, Any]:
        """Return accurate microphone health without reporting false active status."""
        return {
            "ok": not bool(self._last_mic_error),
            "device_index": self._active_device_index,
            "device_name": self._active_device_name,
            "last_error": self._last_mic_error,
            "standby_active": bool(self._standby_enabled and self._stream is not None),
        }

    def _emit_state(self, state: str, mic_state: str = "", text: str = "", error: str = ""):
        if self.state_callback:
            try:
                self.state_callback(state, text=text, mic_state=mic_state, error=error)
            except Exception:
                pass

    def _handle_double_clap(self):
        if self._active_mode or not self._standby_enabled:
            return
        if self.on_double_clap:
            self.on_double_clap()

    def _apply_calibration_floor(self, measured_threshold: float) -> int:
        min_floor = int(self.config.get("min_energy_threshold", 150))
        cfg_floor = int(self.config.get("energy_threshold", 55))
        headroom = int(measured_threshold * 1.45)
        return max(min_floor, cfg_floor, headroom)

    def calibrate(self, duration: float = 0.8, force: bool = False) -> bool:
        """Calibrate audio_manager.recognizer against ambient noise using the active input device."""
        now = time.time()
        if not force and self._last_calibration_time and (now - self._last_calibration_time) < self._calibration_interval:
            return True
        if not self._calibration_lock.acquire(blocking=False):
            return False
        was_standby = self._standby_enabled
        try:
            if was_standby:
                self.pause_standby()
            with self.audio_lock:
                with self.get_microphone() as source:
                    if source.stream is None:
                        raise OSError("Microphone stream failed to open for calibration.")
                    self.recognizer.adjust_for_ambient_noise(source, duration=max(0.2, float(duration)))
                self.recognizer.energy_threshold = self._apply_calibration_floor(self.recognizer.energy_threshold)
                self._last_calibration_time = time.time()
                print(f"[AudioManager] Microphone calibrated (energy_threshold={int(self.recognizer.energy_threshold)})")
                return True
        except Exception as e:
            print(f"[AudioManager] Calibration notice: {e}")
            return False
        finally:
            if was_standby and self._running:
                self.resume_standby()
            self._calibration_lock.release()

    def reset_recognizer(self):
        """Reset the active recognizer instance and mark it for recalibration."""
        self.recognizer = configure_audio_recognizer(sr.Recognizer(), self.config)
        self._last_calibration_time = 0.0

    def resolve_device(self) -> Optional[int]:
        cfg_idx = self.config.get("microphone_device_index")
        pa = get_shared_pyaudio()
        if isinstance(cfg_idx, int):
            try:
                info = pa.get_device_info_by_index(cfg_idx)
                if info.get("maxInputChannels", 0) > 0:
                    self._active_device_index = cfg_idx
                    self._active_device_name = info.get("name", f"Device {cfg_idx}")
                    return cfg_idx
            except Exception:
                pass
        idx = get_default_device_index()
        if idx is not None:
            try:
                info = pa.get_device_info_by_index(idx)
                if info.get("maxInputChannels", 0) > 0:
                    self._active_device_index = idx
                    self._active_device_name = info.get("name", f"Device {idx}")
                    return idx
            except Exception:
                invalidate_device_cache()
        for dev in list_input_devices():
            self._active_device_index = dev["index"]
            self._active_device_name = dev["name"]
            return dev["index"]
        self._active_device_index = None
        self._active_device_name = ""
        return None

    def get_microphone(self) -> PersistentMicrophone:
        idx = self.resolve_device()
        if idx is not None:
            return PersistentMicrophone(device_index=idx)
        return PersistentMicrophone()

    def _open_standby_stream(self) -> bool:
        with self._stream_lock:
            if self._stream is not None:
                return True
            self._emit_state("activating", mic_state="MIC INITIALIZING")
            idx = self.resolve_device()
            if idx is None:
                self._last_mic_error = "No working microphone input device found."
                self._emit_state("mic_error", mic_state="MIC ERROR", error=self._last_mic_error)
                return False
            try:
                pa = get_shared_pyaudio()
                self._stream = pa.open(
                    format=self.format,
                    channels=self.channels,
                    rate=self.sample_rate,
                    input=True,
                    input_device_index=idx,
                    frames_per_buffer=self.chunk,
                )
                self._last_mic_error = ""
                self.clap_detector.device_index = idx
                return True
            except Exception as e:
                self._last_mic_error = f"Microphone open failed: {e}"
                self._stream = None
                self._emit_state("mic_error", mic_state="MIC ERROR", error=self._last_mic_error)
                return False

    def _close_standby_stream(self):
        with self._stream_lock:
            if self._stream is not None:
                try:
                    if not self._stream.is_stopped():
                        self._stream.stop_stream()
                    self._stream.close()
                except Exception:
                    pass
                self._stream = None

    def start_standby_monitor(self):
        """Start the single unified standby monitor thread (clap + wake-word)."""
        if self._running:
            self.resume_standby()
            return
        self._running = True
        self._standby_enabled = True
        self._active_mode = False
        self._standby_thread = threading.Thread(target=self._standby_loop, name="AudioStandbyMonitor", daemon=True)
        self._standby_thread.start()

    def pause_standby(self):
        """Pause standby monitoring and close its stream safely so active STT has exclusive hardware access."""
        self._standby_enabled = False
        self._active_mode = True
        self.clap_detector.pause()
        with self.audio_lock:
            self._close_standby_stream()

    def resume_standby(self):
        """Resume standby monitoring cleanly after active listening finishes."""
        self._active_mode = False
        self.clap_detector.resume()
        self._standby_enabled = True

    def _check_wake_buffer(self, pcm_chunks: List[bytes]):
        if not pcm_chunks or not self._standby_enabled or self._active_mode:
            return
        if not self._wake_lock.acquire(blocking=False):
            return
        try:
            audio_data = sr.AudioData(b"".join(pcm_chunks), self.sample_rate, 2)
            res = transcribe_audio_detailed(self.recognizer, audio_data, prefer_local=True)
            txt = res.get("text", "")
            if txt and is_wake_phrase(txt) and self._standby_enabled and not self._active_mode:
                print(f"\n[Voice Activation] Wake phrase recognized: '{txt}'")
                if self.on_wake_word:
                    self.on_wake_word(txt)
        except Exception as e:
            print(f"[WakeWord Warning] {e}")
        finally:
            self._wake_lock.release()

    def _standby_loop(self):
        speech_buf: List[bytes] = []
        speech_chunks = 0
        silence_chunks = 0
        in_speech = False
        reported_active = False

        while self._running:
            if not self._standby_enabled or self._active_mode:
                reported_active = False
                speech_buf.clear()
                speech_chunks = 0
                silence_chunks = 0
                in_speech = False
                time.sleep(0.05)
                continue

            if not self.audio_lock.acquire(timeout=0.1):
                time.sleep(0.05)
                continue

            try:
                if not self._standby_enabled or self._active_mode:
                    continue

                if self._stream is None:
                    if not self._open_standby_stream():
                        reported_active = False
                        time.sleep(0.5)
                        continue
                    self.clap_detector.resume()
                    reported_active = False

                if not reported_active:
                    self._emit_state("monitoring", mic_state="CLAP DETECTION ACTIVE")
                    reported_active = True

                try:
                    raw_pcm = self._stream.read(self.chunk, exception_on_overflow=False)
                except Exception as e:
                    self._last_mic_error = f"Microphone read error: {e}"
                    invalidate_device_cache()
                    self._close_standby_stream()
                    reported_active = False
                    self._emit_state("mic_error", mic_state="MIC ERROR", error=self._last_mic_error)
                    time.sleep(0.3)
                    continue

                # 1. Double-clap transient detection on this chunk
                if self.clap_detector.process_pcm_chunk(raw_pcm):
                    speech_buf.clear()
                    in_speech = False
                    continue

                # 2. Energy-gated speech buffering for wake-word detection
                rms, _, crest = ClapDetector.calculate_metrics(raw_pcm)
                speech_thresh = max(95.0, self.clap_detector.ambient_rms * 2.8)
                if rms > speech_thresh and crest < 4.5:
                    if not in_speech:
                        in_speech = True
                        speech_buf.clear()
                        speech_chunks = 0
                    silence_chunks = 0
                    speech_chunks += 1
                    speech_buf.append(raw_pcm)
                    if len(speech_buf) >= 90:  # ~2.9s cap
                        buf_copy = list(speech_buf)
                        speech_buf.clear()
                        in_speech = False
                        now_w = time.time()
                        if speech_chunks >= 6 and (now_w - self._last_wake_check_time) >= 0.4:
                            self._last_wake_check_time = now_w
                            threading.Thread(target=self._check_wake_buffer, args=(buf_copy,), daemon=True).start()
                elif in_speech:
                    silence_chunks += 1
                    speech_buf.append(raw_pcm)
                    if silence_chunks >= 14:  # ~450ms end-of-phrase silence
                        buf_copy = list(speech_buf)
                        cnt = speech_chunks
                        speech_buf.clear()
                        in_speech = False
                        speech_chunks = 0
                        silence_chunks = 0
                        now_w = time.time()
                        if cnt >= 6 and (now_w - self._last_wake_check_time) >= 0.4:  # >= 192ms sustained speech
                            self._last_wake_check_time = now_w
                            threading.Thread(target=self._check_wake_buffer, args=(buf_copy,), daemon=True).start()
            finally:
                self.audio_lock.release()

    def capture_and_transcribe(self, timeout: int = 6, phrase_time: int = 10, mode: str = "command") -> Dict[str, Any]:
        """
        Exclusively acquire the microphone, verify stream is open, capture speech, and transcribe.
        Returns structured result dict: {'ok', 'text', 'engine', 'status', 'error'}.
        """
        was_standby = self._standby_enabled
        if was_standby:
            self.pause_standby()

        with self.audio_lock:
            self._emit_state("activating", mic_state="MIC INITIALIZING")
            try:
                with self.get_microphone() as source:
                    if source.stream is None:
                        raise OSError("Microphone stream failed to open.")
                    if self._last_calibration_time == 0.0:
                        self.recognizer.adjust_for_ambient_noise(source, duration=0.45)
                        self.recognizer.energy_threshold = self._apply_calibration_floor(self.recognizer.energy_threshold)
                        self._last_calibration_time = time.time()
                    self._emit_state("listening", mic_state="MIC ACTIVE")
                    audio = self.recognizer.listen(
                        source,
                        timeout=max(1, int(timeout)),
                        phrase_time_limit=max(1, int(phrase_time)),
                    )
                    self._last_mic_error = ""
                    self.last_audio_data = audio
            except sr.WaitTimeoutError:
                self._last_mic_error = ""
                return {"ok": False, "text": "", "engine": "none", "status": "timeout", "reason": "no_speech", "error": ""}
            except Exception as e:
                invalidate_device_cache()
                self._active_device_index = None
                self._last_mic_error = f"Microphone error: {e}"
                self._emit_state("mic_error", mic_state="MIC ERROR", error=self._last_mic_error)
                return {"ok": False, "text": "", "engine": "none", "status": "mic_error", "reason": "mic_unavailable", "error": self._last_mic_error}

        self._emit_state("speech_detected", mic_state="SPEECH DETECTED")
        time.sleep(0.03)
        self._emit_state("transcribing", mic_state="TRANSCRIBING")

        # Non-blocking lightweight speaker personalization (never blocks or acts as security auth)
        try:
            from modules.voice_id import get_speaker_identifier
            sp_id = get_speaker_identifier()
            if sp_id.is_enrolled():
                pcm16 = audio.get_raw_data(convert_rate=16000, convert_width=2)
                self.last_speaker_info = sp_id.identify(pcm16, sample_rate=16000)
            else:
                self.last_speaker_info = {"status": "unenrolled", "is_owner": None, "similarity": 0.0, "is_security_auth": False}
        except Exception:
            self.last_speaker_info = {"status": "uncertain", "is_owner": None, "similarity": 0.0, "is_security_auth": False}

        res = transcribe_audio_detailed(self.recognizer, audio, prefer_local=True)
        res["speaker"] = self.last_speaker_info
        if res["ok"]:
            self._emit_state("transcription_complete", mic_state="TRANSCRIPTION COMPLETE", text=res["text"])
        elif res["status"] in ("network_error", "model_unavailable", "timeout", "error"):
            self._emit_state("listening", mic_state="MIC ACTIVE", error=res["error"])
        else:
            self._emit_state("listening", mic_state="MIC ACTIVE")
        return res

    def shutdown(self):
        """Stop all audio capture, close streams, and terminate shared PyAudio."""
        self._running = False
        self._standby_enabled = False
        self.clap_detector.stop()
        if self._standby_thread and self._standby_thread.is_alive():
            self._standby_thread.join(timeout=1.5)
        self._close_standby_stream()
        terminate_shared_pyaudio()
