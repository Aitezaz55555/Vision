"""
VISION AI - High-Performance Continuous Double-Clap Detection Engine
Provides low-latency, adaptive transient peak impulse detection using continuous
audio streaming with Exponential Moving Average (EMA) ambient floor tracking.

Supports both:
- Coordinated single-stream mode via process_pcm_chunk(raw_pcm) driven by AudioInputManager
- Standalone background mode via start() / pause() / resume() / stop()
"""

import math
import struct
import threading
import time
from typing import Optional, Callable, Tuple
import pyaudio
from modules.stt import get_shared_pyaudio


class ClapDetector:
    """
    Continuous double-clap detector with adaptive ambient tracking,
    crest factor impulse verification, configurable thresholds, and cooldown protection.
    """

    def __init__(
        self,
        device_index: Optional[int] = None,
        min_interval: float = 0.12,
        max_interval: float = 0.85,
        debounce: float = 0.10,
        cooldown: float = 1.20,
        sensitivity: str = "medium",
        diagnostic_mode: bool = False,
        on_double_clap: Optional[Callable[[], None]] = None,
        on_single_clap: Optional[Callable[[float], None]] = None,
        sample_rate: int = 16000,
        chunk_size: int = 512,
        crest_min: float = 2.4,
    ):
        self.device_index = device_index
        self.min_interval = min_interval
        self.max_interval = max_interval
        self.debounce = debounce
        self.cooldown = cooldown
        self.sensitivity = sensitivity.lower()
        self.diagnostic_mode = diagnostic_mode
        self.on_double_clap = on_double_clap
        self.on_single_clap = on_single_clap

        # Audio stream parameters (16kHz/512 = 32ms window; compatible with unified STT stream)
        self.format = pyaudio.paInt16
        self.channels = 1
        self.rate = sample_rate
        self.chunk = chunk_size
        self.crest_min = crest_min

        # State flags
        self._running = False
        self._paused = False
        self._thread: Optional[threading.Thread] = None
        self._stream_lock = threading.RLock()
        self._pa: Optional[pyaudio.PyAudio] = None
        self._stream: Optional[pyaudio.Stream] = None

        # Telemetry / metrics
        self.ambient_rms = 18.0
        self.ambient_peak = 140.0
        self.last_clap_time = 0.0
        self.first_clap_time = 0.0
        self.last_trigger_time = 0.0
        self.clap_count = 0
        self.last_interval = 0.0
        self.measured_latencies = []

        # Sensitivity multipliers
        mults = {"high": (2.8, 3.0), "low": (4.5, 4.8), "medium": (3.4, 3.6)}
        self.rms_mult, self.peak_mult = mults.get(self.sensitivity, (3.4, 3.6))

    @staticmethod
    def calculate_metrics(raw_pcm: bytes) -> Tuple[float, int, float]:
        """Calculates RMS, Peak amplitude, and Crest factor (Peak / RMS)."""
        count = len(raw_pcm) // 2
        if count == 0:
            return 0.0, 0, 0.0
        shorts = struct.unpack(f"{count}h", raw_pcm[: count * 2])
        peak = max(abs(s) for s in shorts)
        rms = math.sqrt(sum(s * s for s in shorts) / count)
        crest = peak / (rms + 1e-6)
        return rms, peak, crest

    def reset_state(self):
        """Reset clap sequence counters without resetting learned ambient floor."""
        self.clap_count = 0
        self.first_clap_time = 0.0
        self.last_clap_time = 0.0

    def process_pcm_chunk(self, raw_pcm: bytes, now: Optional[float] = None) -> bool:
        """
        Process a single PCM chunk and detect double-claps.
        Returns True if a valid double-clap was detected in this chunk.
        """
        if self._paused or not raw_pcm:
            return False

        t = now if now is not None else time.time()

        # Cooldown after a double-clap trigger to prevent repeated activations
        if self.last_trigger_time and (t - self.last_trigger_time) < self.cooldown:
            return False

        rms, peak, crest = self.calculate_metrics(raw_pcm)

        # Dynamic adaptive thresholds with sane safety bounds
        target_rms = max(28.0, self.ambient_rms * self.rms_mult)
        target_peak = max(220, int(self.ambient_peak * self.peak_mult))

        is_impulse = (rms > target_rms) and (peak > target_peak) and (crest >= self.crest_min)

        if not is_impulse:
            self.ambient_rms = 0.96 * self.ambient_rms + 0.04 * rms
            self.ambient_peak = 0.96 * self.ambient_peak + 0.04 * peak

            # Expire stale single clap if window elapsed
            if self.clap_count == 1 and (t - self.first_clap_time) > self.max_interval:
                self.clap_count = 0
                self.first_clap_time = 0.0
            return False

        # Debounce: ignore ringing / reflections within debounce window of same clap
        if self.last_clap_time and (t - self.last_clap_time) < self.debounce:
            return False

        self.last_clap_time = t

        if self.clap_count == 0:
            self.clap_count = 1
            self.first_clap_time = t
            if self.diagnostic_mode:
                print(f"  -> [Clap 1/2] Peak: {peak} | RMS: {rms:.1f} | Crest: {crest:.1f} -> Awaiting 2nd clap...")
            if self.on_single_clap:
                try:
                    self.on_single_clap(t)
                except Exception:
                    pass
            return False

        interval = t - self.first_clap_time
        if interval < self.min_interval:
            # Too close (echo / reverb)
            return False

        if interval <= self.max_interval:
            self.last_interval = interval
            self.measured_latencies.append(interval)
            self.clap_count = 0
            self.first_clap_time = 0.0
            self.last_trigger_time = t
            if self.diagnostic_mode:
                print(f"  -> [Clap 2/2] Double-clap confirmed! Interval: {interval*1000:.0f}ms")
            if self.on_double_clap:
                try:
                    self.on_double_clap()
                except Exception as e:
                    print(f"[ClapDetector] Callback error: {e}")
            return True

        # Outside detection window: treat this clap as the new 1st clap
        self.clap_count = 1
        self.first_clap_time = t
        if self.on_single_clap:
            try:
                self.on_single_clap(t)
            except Exception:
                pass
        return False

    def find_input_device(self) -> Tuple[Optional[int], str]:
        """Resolves configured device index or system default capture device."""
        pa = get_shared_pyaudio()
        if self.device_index is not None:
            try:
                info = pa.get_device_info_by_index(self.device_index)
                if info.get("maxInputChannels", 0) > 0:
                    return self.device_index, info.get("name", "Unknown")
            except Exception:
                pass

        try:
            default_info = pa.get_default_input_device_info()
            if default_info.get("maxInputChannels", 0) > 0:
                return default_info.get("index"), default_info.get("name", "Default Mic")
        except Exception:
            pass

        for i in range(pa.get_device_count()):
            try:
                info = pa.get_device_info_by_index(i)
                if info.get("maxInputChannels", 0) > 0:
                    return i, info.get("name", "Fallback Mic")
            except Exception:
                continue

        return None, "No input device"

    def start(self):
        """Starts standalone continuous background clap detection thread."""
        if self._running:
            return
        self._running = True
        self._paused = False
        self._thread = threading.Thread(target=self._run_loop, name="ClapDetectorThread", daemon=True)
        self._thread.start()

    def pause(self):
        """Pauses clap processing and cleanly closes any standalone hardware stream."""
        self._paused = True
        self.reset_state()
        self._cleanup_stream()

    def resume(self):
        """Resumes clap monitoring cleanly."""
        self.reset_state()
        self._paused = False

    def stop(self):
        """Stops the detection thread and releases audio resources."""
        self._running = False
        self._paused = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._cleanup_stream()

    def _open_stream(self) -> bool:
        with self._stream_lock:
            if self._stream is not None:
                return True
            dev_idx, dev_name = self.find_input_device()
            if dev_idx is None:
                return False
            try:
                self._pa = get_shared_pyaudio()
                self._stream = self._pa.open(
                    format=self.format,
                    channels=self.channels,
                    rate=self.rate,
                    input=True,
                    input_device_index=dev_idx,
                    frames_per_buffer=self.chunk,
                )
                return True
            except Exception as e:
                print(f"[ClapDetector] Audio stream open error on {dev_name}: {e}")
                self._cleanup_stream()
                return False

    def _cleanup_stream(self):
        with self._stream_lock:
            if self._stream:
                try:
                    if not self._stream.is_stopped():
                        self._stream.stop_stream()
                    self._stream.close()
                except Exception:
                    pass
                self._stream = None
            self._pa = None

    def _run_loop(self):
        """Standalone audio streaming loop when not driven by AudioInputManager."""
        if not self._open_stream():
            print("[ClapDetector] Error: Could not open microphone stream.")
            self._running = False
            return

        while self._running:
            if self._paused:
                time.sleep(0.05)
                continue

            with self._stream_lock:
                if self._stream is None and not self._open_stream():
                    time.sleep(0.2)
                    continue
                stream = self._stream

            try:
                data = stream.read(self.chunk, exception_on_overflow=False)
            except Exception:
                self._cleanup_stream()
                time.sleep(0.1)
                continue

            self.process_pcm_chunk(data)
