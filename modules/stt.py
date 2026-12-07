"""
VISION AI - Advanced Speech Recognition Subsystem (STT)
High-accuracy, multi-engine speech recognition pipeline with local/offline
faster-whisper inference, multi-accent Indian English support, adaptive noise
calibration, and fallback to online Google Speech and Windows SAPI.
"""

import io
import os
import sys
import threading
import time
from typing import Optional, Tuple, List, Dict, Any

import numpy as np
import speech_recognition as sr

# Global state and background model instance
_whisper_model = None
_whisper_lock = threading.Lock()
_whisper_loading = False
_whisper_ready = False
_whisper_failed = False
_whisper_last_error = ""
_whisper_failed_at = 0.0

# Audio device cache
_cached_mic_index: Optional[int] = None
_shared_pyaudio = None
_shared_pyaudio_lock = threading.Lock()


def get_shared_pyaudio():
    """Returns a process-wide shared PyAudio instance to prevent PortAudio re-initialization/termination churn."""
    global _shared_pyaudio
    with _shared_pyaudio_lock:
        if _shared_pyaudio is None:
            import pyaudio
            _shared_pyaudio = pyaudio.PyAudio()
        return _shared_pyaudio


def terminate_shared_pyaudio():
    """Cleanly terminates the shared PyAudio instance on application shutdown."""
    global _shared_pyaudio, _cached_mic_index
    with _shared_pyaudio_lock:
        if _shared_pyaudio is not None:
            try:
                _shared_pyaudio.terminate()
            except Exception:
                pass
            _shared_pyaudio = None
            _cached_mic_index = None


def invalidate_device_cache():
    """Clear cached microphone index so device enumeration re-probes available hardware."""
    global _cached_mic_index
    _cached_mic_index = None


def list_input_devices() -> List[Dict[str, Any]]:
    """Return available audio input devices (excluding output-only devices)."""
    devices: List[Dict[str, Any]] = []
    try:
        p = get_shared_pyaudio()
        for i in range(p.get_device_count()):
            try:
                d = p.get_device_info_by_index(i)
                if d.get("maxInputChannels", 0) > 0:
                    devices.append({
                        "index": i,
                        "name": d.get("name", f"Device {i}"),
                        "channels": int(d.get("maxInputChannels", 1)),
                        "default_sample_rate": float(d.get("defaultSampleRate", 16000.0)),
                    })
            except Exception:
                continue
    except Exception:
        pass
    return devices


class PersistentMicrophone(sr.Microphone):
    """
    Subclass of SpeechRecognition Microphone that binds to the process-wide shared PyAudio instance.
    Never calls audio.terminate() on context exit, preventing cross-thread PortAudio stream corruption.
    Falls back to system default or first working input device if configured device_index fails to open.
    Wraps the raw stream in MicrophoneStream to guarantee exception_on_overflow=False.
    """
    def __enter__(self):
        assert self.stream is None, "This audio source is already inside a context manager"
        self.audio = get_shared_pyaudio()
        open_kwargs = dict(
            input=True,
            format=self.format,
            channels=1,
            rate=self.SAMPLE_RATE,
            frames_per_buffer=self.CHUNK,
            input_device_index=self.device_index,
        )
        try:
            raw_stream = self.audio.open(**open_kwargs)
        except Exception as primary_err:
            invalidate_device_cache()
            candidates: List[Optional[int]] = []
            fallback_idx = get_default_device_index()
            if fallback_idx is not None and fallback_idx != self.device_index:
                candidates.append(fallback_idx)
            for dev in list_input_devices():
                if dev["index"] != self.device_index and dev["index"] not in candidates:
                    candidates.append(dev["index"])
            if self.device_index is not None:
                candidates.append(None)

            raw_stream = None
            for cand in candidates:
                try:
                    open_kwargs["input_device_index"] = cand
                    raw_stream = self.audio.open(**open_kwargs)
                    self.device_index = cand
                    break
                except Exception:
                    continue
            if raw_stream is None:
                raise primary_err
        self.stream = sr.Microphone.MicrophoneStream(raw_stream)
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        if self.stream is not None:
            try:
                self.stream.close()
            except Exception:
                pass
            self.stream = None
        # Intentionally omit self.audio.terminate() - keeps PortAudio alive for the process lifecycle.


def get_default_device_index() -> Optional[int]:
    """Find the default Windows recording device index via PyAudio, validating it is still an input device."""
    global _cached_mic_index
    try:
        p = get_shared_pyaudio()
        if _cached_mic_index is not None:
            try:
                cached_info = p.get_device_info_by_index(_cached_mic_index)
                if cached_info.get("maxInputChannels", 0) > 0:
                    return _cached_mic_index
            except Exception:
                _cached_mic_index = None

        try:
            info = p.get_default_input_device_info()
            if info.get("maxInputChannels", 0) > 0:
                idx = int(info.get("index", 1))
                _cached_mic_index = idx
                return idx
        except Exception:
            pass

        # Fallback to searching first available input device
        for i in range(p.get_device_count()):
            try:
                d = p.get_device_info_by_index(i)
                if d.get("maxInputChannels", 0) > 0:
                    _cached_mic_index = i
                    return i
            except Exception:
                continue
    except Exception:
        pass
    return None


def get_microphone(device_index: Optional[int] = None) -> sr.Microphone:
    """Return PersistentMicrophone with resolved optimal device index."""
    if device_index is not None:
        return PersistentMicrophone(device_index=device_index)
    idx = get_default_device_index()
    if idx is not None:
        try:
            return PersistentMicrophone(device_index=idx)
        except Exception:
            pass
    return PersistentMicrophone()


def init_whisper_async(model_size: str = "tiny.en", force: bool = False, retry_cooldown: float = 60.0):
    """Initialize faster-whisper in background thread with zero startup latency and retry support."""
    global _whisper_loading
    if _whisper_ready or _whisper_loading:
        return
    if _whisper_failed and not force and (time.time() - _whisper_failed_at) < retry_cooldown:
        return

    def _loader():
        global _whisper_model, _whisper_ready, _whisper_loading, _whisper_failed, _whisper_last_error, _whisper_failed_at
        _whisper_loading = True
        try:
            from faster_whisper import WhisperModel
            model = WhisperModel(model_size, device="cpu", compute_type="int8", cpu_threads=4)
            with _whisper_lock:
                _whisper_model = model
                _whisper_ready = True
                _whisper_failed = False
                _whisper_last_error = ""
            print(f"[STT] Local Whisper ({model_size}) ready for speech transcription.")
        except Exception as e:
            _whisper_failed = True
            _whisper_failed_at = time.time()
            _whisper_last_error = str(e)
            print(f"[STT] Notice: Whisper local loader unavailable: {e}")
        finally:
            _whisper_loading = False

    t = threading.Thread(target=_loader, name="WhisperSTTLoader", daemon=True)
    t.start()


def get_whisper_status() -> Dict[str, Any]:
    return {
        "ready": is_whisper_ready(),
        "loading": _whisper_loading,
        "failed": _whisper_failed,
        "error": _whisper_last_error,
    }


def is_whisper_ready() -> bool:
    return _whisper_ready and _whisper_model is not None


def audio_to_float32(audio_data: sr.AudioData) -> np.ndarray:
    """Convert sr.AudioData to 16kHz mono float32 numpy array normalized to [-1.0, 1.0]."""
    raw_pcm = audio_data.get_raw_data(convert_rate=16000, convert_width=2)
    return np.frombuffer(raw_pcm, dtype=np.int16).astype(np.float32) / 32768.0


def transcribe_whisper(audio_data: sr.AudioData) -> str:
    """Transcribe speech using local offline faster-whisper model."""
    if not is_whisper_ready():
        return ""
    try:
        audio_np = audio_to_float32(audio_data)
        if len(audio_np) < 1600:  # Under 100ms
            return ""

        with _whisper_lock:
            if _whisper_model is None:
                return ""
            segments, info = _whisper_model.transcribe(
                audio_np,
                beam_size=2,
                language="en",
                temperature=0.0,
                vad_filter=True,
                vad_parameters=dict(min_silence_duration_ms=400)
            )
            text = " ".join(s.text.strip() for s in segments if s.text).strip()
            return text
    except Exception as e:
        print(f"[STT] Whisper transcription warning: {e}")
        return ""


def transcribe_google_cascade_detailed(recognizer: sr.Recognizer, audio_data: sr.AudioData) -> Tuple[str, str, str]:
    """
    Cascaded Google Speech recognition returning (text, status, error_message):
    Priority 1: en-IN, Priority 2: en-US, Priority 3: en-GB.
    """
    had_unknown = False
    for lang in ("en-IN", "en-US", "en-GB"):
        try:
            text = recognizer.recognize_google(audio_data, language=lang).strip()
            if text:
                return text, "ok", ""
        except sr.UnknownValueError:
            had_unknown = True
            continue
        except sr.RequestError as e:
            return "", "network_error", f"Google Speech request failed: {e}"
        except TimeoutError as e:
            return "", "timeout", f"Google Speech timed out: {e}"
        except Exception as e:
            err_l = str(e).lower()
            if "timed out" in err_l or "timeout" in err_l:
                return "", "timeout", f"Speech recognition timed out: {e}"
            return "", "error", f"Speech recognition error: {e}"
    if had_unknown:
        return "", "empty_speech", "Speech was unintelligible or too quiet to recognize."
    return "", "empty_speech", ""


def transcribe_google_cascade(recognizer: sr.Recognizer, audio_data: sr.AudioData) -> str:
    text, _, _ = transcribe_google_cascade_detailed(recognizer, audio_data)
    return text


def transcribe_sapi_fallback(audio_data: sr.AudioData) -> str:
    """Offline Windows SAPI speech fallback using SpFileStream + SpInProcRecoContext."""
    import tempfile
    tmp_wav = None
    com_inited = False
    try:
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        com_inited = True

        wav_bytes = audio_data.get_wav_data(convert_rate=16000, convert_width=2)
        f = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
        f.write(wav_bytes)
        f.close()
        tmp_wav = f.name

        class _SapiEvents:
            text = ""
            done = False

            def OnRecognition(self, StreamNumber, StreamPosition, RecognitionType, Result):
                try:
                    res_obj = win32com.client.Dispatch(Result)
                    self.text = (res_obj.PhraseInfo.GetText() or "").strip()
                except Exception:
                    pass
                self.done = True

            def OnEndStream(self, StreamNumber, StreamPosition, StreamReleased):
                self.done = True

        stream = win32com.client.Dispatch("SAPI.SpFileStream")
        stream.Open(tmp_wav, 0)  # SSFMOpenForRead = 0
        try:
            rec_ctx = win32com.client.DispatchWithEvents("SAPI.SpInProcRecoContext", _SapiEvents)
            rec_ctx.Recognizer.AudioInputStream = stream
            grammar = rec_ctx.CreateGrammar()
            grammar.DictationSetState(1)
            t_end = time.time() + 1.8
            while not rec_ctx.done and time.time() < t_end:
                pythoncom.PumpWaitingMessages()
                time.sleep(0.02)
            return rec_ctx.text.strip()
        finally:
            try:
                stream.Close()
            except Exception:
                pass
    except Exception:
        return ""
    finally:
        if com_inited:
            try:
                import pythoncom
                pythoncom.CoUninitialize()
            except Exception:
                pass
        if tmp_wav and os.path.exists(tmp_wav):
            try:
                os.remove(tmp_wav)
            except Exception:
                pass


def transcribe_audio_detailed(
    recognizer: Optional[sr.Recognizer],
    audio_data: sr.AudioData,
    prefer_local: bool = True
) -> Dict[str, Any]:
    """
    Unified multi-engine transcription returning structured diagnostics:
    {'ok': bool, 'text': str, 'engine': str, 'status': str, 'reason': str, 'error': str}
    Reasons distinguish: no_speech, unintelligible, network_unavailable, engine_unavailable.
    """
    raw_pcm = audio_data.get_raw_data(convert_rate=16000, convert_width=2)
    if len(raw_pcm) < 320:  # < 10ms of audio
        return {
            "ok": False, "text": "", "engine": "none",
            "status": "empty_speech", "reason": "no_speech",
            "error": "No speech detected (audio too short).",
        }

    # 1. Local Whisper
    if prefer_local and is_whisper_ready():
        text = transcribe_whisper(audio_data)
        if text:
            return {"ok": True, "text": text, "engine": "local_whisper", "status": "ok", "reason": "ok", "error": ""}

    # 2. Google multi-accent cascade
    if recognizer is not None:
        text, g_status, g_err = transcribe_google_cascade_detailed(recognizer, audio_data)
        if text:
            return {"ok": True, "text": text, "engine": "google_cascade", "status": "ok", "reason": "ok", "error": ""}
    else:
        g_status, g_err = "error", "Speech recognizer not initialized."

    # 3. Secondary local Whisper check if not preferred earlier
    if not prefer_local and is_whisper_ready():
        text = transcribe_whisper(audio_data)
        if text:
            return {"ok": True, "text": text, "engine": "local_whisper", "status": "ok", "reason": "ok", "error": ""}

    # 4. Windows SAPI offline fallback
    sapi_txt = transcribe_sapi_fallback(audio_data)
    if sapi_txt:
        return {"ok": True, "text": sapi_txt, "engine": "windows_sapi", "status": "ok", "reason": "ok", "error": ""}

    if not is_whisper_ready() and g_status == "network_error":
        detail = f"{g_err}; local Whisper unavailable ({_whisper_last_error or 'not loaded'})"
        return {
            "ok": False, "text": "", "engine": "none",
            "status": "model_unavailable", "reason": "network_unavailable",
            "error": detail,
        }

    if recognizer is None and not is_whisper_ready():
        return {
            "ok": False, "text": "", "engine": "none",
            "status": "model_unavailable", "reason": "engine_unavailable",
            "error": "No STT engine available.",
        }

    reason = "unintelligible" if g_status == "empty_speech" else (g_status or "no_speech")
    return {
        "ok": False, "text": "", "engine": "none",
        "status": g_status or "empty_speech", "reason": reason,
        "error": g_err,
    }


def transcribe_audio(
    recognizer: sr.Recognizer,
    audio_data: sr.AudioData,
    prefer_local: bool = True
) -> Tuple[str, str]:
    """Backward-compatible wrapper returning (transcribed_text, engine_used)."""
    res = transcribe_audio_detailed(recognizer, audio_data, prefer_local=prefer_local)
    return res["text"], res["engine"]


def configure_audio_recognizer(recognizer: sr.Recognizer, config: Optional[Dict[str, Any]] = None) -> sr.Recognizer:
    """
    Configure recognizer for natural, multi-sentence speech and Indian English pacing:
    - pause_threshold = 1.25s (prevents cutting off when user pauses between words)
    - phrase_threshold = 0.3s (prevents keyboard clicks/breaths from triggering)
    - non_speaking_duration = 0.5s
    - dynamic_energy_ratio = 1.35
    """
    cfg = config or {}
    recognizer.pause_threshold = float(cfg.get("pause_threshold", 1.25))
    recognizer.phrase_threshold = float(cfg.get("phrase_threshold", 0.30))
    recognizer.non_speaking_duration = float(cfg.get("non_speaking_duration", 0.50))
    recognizer.dynamic_energy_threshold = True
    recognizer.dynamic_energy_adjustment_damping = 0.15
    recognizer.dynamic_energy_ratio = 1.35
    recognizer.energy_threshold = int(cfg.get("energy_threshold", 250))
    recognizer.operation_timeout = float(cfg.get("stt_timeout_sec", 6.0))
    return recognizer
