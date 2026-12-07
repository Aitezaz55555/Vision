"""
VISION AI - Lightweight Personalized Speaker Identification (Personalization Only)
Extracts compact spectral/MFCC-style acoustic embeddings from 16kHz mono PCM using NumPy.

IMPORTANT SECURITY BOUNDARY:
- Used strictly for personalization (e.g., recognizing the primary user's voice).
- NEVER used as a security/authentication gate for sensitive operations.
- Never blocks normal assistant operation when unenrolled or uncertain.
"""

import json
import os
import threading
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

SCRIPT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_PROFILE_PATH = os.path.join(SCRIPT_DIR, "data", "voice_profile.json")

_profile_lock = threading.RLock()


def _hz_to_mel(hz: float) -> float:
    return 2595.0 * np.log10(1.0 + hz / 700.0)


def _mel_to_hz(mel: float) -> float:
    return 700.0 * (10.0 ** (mel / 2595.0) - 1.0)


def _build_mel_filterbank(num_filters: int = 20, fft_size: int = 512, sample_rate: int = 16000) -> np.ndarray:
    low_mel = _hz_to_mel(80.0)
    high_mel = _hz_to_mel(sample_rate / 2.0)
    mel_points = np.linspace(low_mel, high_mel, num_filters + 2)
    hz_points = np.array([_mel_to_hz(m) for m in mel_points])
    bins = np.floor((fft_size + 1) * hz_points / sample_rate).astype(int)

    fbank = np.zeros((num_filters, fft_size // 2 + 1), dtype=np.float32)
    for m in range(1, num_filters + 1):
        f_left, f_center, f_right = bins[m - 1], bins[m], bins[m + 1]
        if f_center > f_left:
            for k in range(f_left, f_center):
                fbank[m - 1, k] = (k - f_left) / (f_center - f_left)
        if f_right > f_center:
            for k in range(f_center, f_right):
                fbank[m - 1, k] = (f_right - k) / (f_right - f_center)
    return fbank


_MEL_FBANK = _build_mel_filterbank(num_filters=20, fft_size=512, sample_rate=16000)


def extract_voice_embedding(pcm_or_float: Any, sample_rate: int = 16000) -> Optional[np.ndarray]:
    """
    Compute a normalized 40-D acoustic voiceprint (20 log-mel means + 20 log-mel stds)
    over active voiced frames. Returns None if audio is too short or silent.
    """
    if isinstance(pcm_or_float, (bytes, bytearray)):
        samples = np.frombuffer(pcm_or_float, dtype=np.int16).astype(np.float32) / 32768.0
    else:
        samples = np.asarray(pcm_or_float, dtype=np.float32)

    if samples.size < int(sample_rate * 0.25):  # Require at least 250ms
        return None

    # Pre-emphasis
    emphasized = np.append(samples[0], samples[1:] - 0.97 * samples[:-1])

    frame_len = 512
    hop = 160
    if emphasized.size < frame_len:
        return None

    num_frames = 1 + (emphasized.size - frame_len) // hop
    frames = np.lib.stride_tricks.as_strided(
        emphasized,
        shape=(num_frames, frame_len),
        strides=(emphasized.strides[0] * hop, emphasized.strides[0]),
    ).copy()

    # Keep only active speech frames (energy > 15% of median/peak threshold)
    frame_rms = np.sqrt(np.mean(frames ** 2, axis=1) + 1e-12)
    peak_rms = float(np.max(frame_rms))
    if peak_rms < 0.005:
        return None
    voiced = frames[frame_rms > max(0.003, peak_rms * 0.15)]
    if voiced.shape[0] < 3:
        return None

    window = np.hamming(frame_len).astype(np.float32)
    windowed = voiced * window
    mag = np.abs(np.fft.rfft(windowed, n=frame_len)) ** 2
    mel_spec = np.log(np.dot(mag, _MEL_FBANK.T) + 1e-8)

    # Cepstral mean normalization per utterance to reduce channel/mic gain variance
    mel_norm = mel_spec - np.mean(mel_spec, axis=1, keepdims=True)
    feat = np.concatenate([np.mean(mel_norm, axis=0), np.std(mel_norm, axis=0)]).astype(np.float32)

    norm = float(np.linalg.norm(feat))
    if norm < 1e-8:
        return None
    return feat / norm


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom < 1e-12:
        return 0.0
    return float(np.dot(a, b) / denom)


class SpeakerIdentifier:
    """
    Manages owner voiceprint enrollment and non-blocking speaker personalization.
    """

    def __init__(
        self,
        profile_path: Optional[str] = None,
        owner_threshold: float = 0.82,
        uncertain_threshold: float = 0.68,
    ):
        self.profile_path = profile_path or DEFAULT_PROFILE_PATH
        self.owner_threshold = owner_threshold
        self.uncertain_threshold = uncertain_threshold
        self._owner_embedding: Optional[np.ndarray] = None
        self._sample_count: int = 0
        self._load_profile()

    def _load_profile(self):
        with _profile_lock:
            if not os.path.isfile(self.profile_path):
                return
            try:
                with open(self.profile_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                emb = data.get("embedding")
                if isinstance(emb, list) and len(emb) == 40:
                    self._owner_embedding = np.asarray(emb, dtype=np.float32)
                    self._sample_count = int(data.get("sample_count", 1))
            except Exception:
                self._owner_embedding = None

    def _save_profile(self):
        with _profile_lock:
            if self._owner_embedding is None:
                return
            parent = os.path.dirname(os.path.abspath(self.profile_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
            tmp = self.profile_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "embedding": [float(x) for x in self._owner_embedding],
                        "sample_count": self._sample_count,
                        "is_security_auth": False,
                    },
                    f,
                    indent=2,
                )
            os.replace(tmp, self.profile_path)

    def is_enrolled(self) -> bool:
        return self._owner_embedding is not None

    def enroll_sample(self, pcm_or_float: Any, sample_rate: int = 16000) -> Tuple[bool, str]:
        """Enroll or refine the primary owner's voiceprint."""
        emb = extract_voice_embedding(pcm_or_float, sample_rate=sample_rate)
        if emb is None:
            return False, "Audio sample was too short or quiet to build a voice profile."

        with _profile_lock:
            if self._owner_embedding is None:
                self._owner_embedding = emb
                self._sample_count = 1
            else:
                n = self._sample_count
                blended = (self._owner_embedding * n + emb) / (n + 1)
                norm = float(np.linalg.norm(blended))
                self._owner_embedding = blended / max(norm, 1e-8)
                self._sample_count = n + 1
            self._save_profile()
        return True, f"Voice profile updated ({self._sample_count} sample(s))."

    def identify(self, pcm_or_float: Any, sample_rate: int = 16000) -> Dict[str, Any]:
        """
        Identify whether audio matches the enrolled owner profile.
        Always returns is_security_auth=False and never blocks assistant usage.
        """
        if self._owner_embedding is None:
            return {
                "status": "unenrolled",
                "is_owner": None,
                "similarity": 0.0,
                "is_security_auth": False,
            }

        emb = extract_voice_embedding(pcm_or_float, sample_rate=sample_rate)
        if emb is None:
            return {
                "status": "uncertain",
                "is_owner": None,
                "similarity": 0.0,
                "is_security_auth": False,
            }

        sim = cosine_similarity(self._owner_embedding, emb)
        if sim >= self.owner_threshold:
            status = "owner"
            is_owner: Optional[bool] = True
        elif sim >= self.uncertain_threshold:
            status = "uncertain"
            is_owner = None
        else:
            status = "other"
            is_owner = False

        return {
            "status": status,
            "is_owner": is_owner,
            "similarity": round(sim, 4),
            "is_security_auth": False,
        }


_default_speaker_id: Optional[SpeakerIdentifier] = None


def get_speaker_identifier() -> SpeakerIdentifier:
    global _default_speaker_id
    if _default_speaker_id is None:
        _default_speaker_id = SpeakerIdentifier()
    return _default_speaker_id
