"""
VISION Phase 2 Verification Suite: Voice Reliability, Speaker ID & Natural Conversation
Clearly distinguishes REAL HARDWARE tests from SIMULATED tests.
Isolates temporary files so real user data/profiles are untouched.
"""

import os
import shutil
import sys
import tempfile
import time
import numpy as np
import speech_recognition as sr

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import vision
from modules.audio_manager import AudioInputManager
from modules.stt import configure_audio_recognizer, transcribe_audio_detailed, transcribe_sapi_fallback
from modules.voice_id import SpeakerIdentifier


def _make_voice_tone(freqs, duration=0.8, sr_rate=16000):
    t = np.linspace(0, duration, int(sr_rate * duration), endpoint=False, dtype=np.float32)
    sig = sum(amp * np.sin(2 * np.pi * f * t) for f, amp in freqs)
    sig = sig / (np.max(np.abs(sig)) + 1e-6) * 0.4
    return (sig * 32767.0).astype(np.int16).tobytes()


def run_phase2_voice_tests():
    tmp_dir = tempfile.mkdtemp(prefix="vision_p2_voice_")
    try:
        # ------------------------------------------------------------------
        # 1. REAL MICROPHONE HARDWARE TEST
        # ------------------------------------------------------------------
        print("=== [REAL HARDWARE] 1. MICROPHONE CAPTURE & HEALTH ===")
        states = []
        mgr = AudioInputManager(
            config=vision.CONFIG,
            state_callback=lambda st, **kw: states.append((st, kw.get("mic_state", ""), kw.get("error", ""))),
        )
        dev_idx = mgr.resolve_device()
        assert dev_idx is not None, "No real microphone device resolved"
        with mgr.get_microphone() as src:
            assert src.stream is not None, "Real microphone stream failed to open"
            chunk = src.stream.read(1024)
            assert len(chunk) > 0
        health = mgr.get_mic_health()
        assert health["ok"] is True and health["device_index"] == dev_idx, health
        print(f"REAL HARDWARE PASSED -> device=[{dev_idx}] {health['device_name']}")

        # ------------------------------------------------------------------
        # 2. SIMULATED MICROPHONE DISCONNECTION & RECOVERY
        # ------------------------------------------------------------------
        print("\n=== [SIMULATED] 2. MICROPHONE DISCONNECTION & RECOVERY ===")
        orig_get_mic = mgr.get_microphone

        class _BrokenMic:
            def __enter__(self):
                raise OSError("Simulated USB mic unplugged")

            def __exit__(self, *a):
                return False

        mgr.get_microphone = lambda: _BrokenMic()
        res_err = mgr.capture_and_transcribe(timeout=1, phrase_time=1)
        assert not res_err["ok"] and res_err["status"] == "mic_error"
        assert mgr.get_mic_health()["ok"] is False
        assert any(s[1] == "MIC ERROR" for s in states), states
        # Restore real mic and verify recovery
        mgr.get_microphone = orig_get_mic
        with mgr.get_microphone() as src:
            assert src.stream is not None
        print("SIMULATED DISCONNECTION & RECOVERY PASSED")

        # ------------------------------------------------------------------
        # 3. SIMULATED STT TIMEOUT & SAPI FALLBACK
        # ------------------------------------------------------------------
        print("\n=== [SIMULATED] 3. STT TIMEOUT & OFFLINE SAPI FALLBACK ===")
        rec = configure_audio_recognizer(sr.Recognizer(), {"stt_timeout_sec": 3.5})
        assert rec.operation_timeout == 3.5

        # Empty/too-short audio
        short_ad = sr.AudioData(b"\x00\x00" * 50, 16000, 2)
        res_short = transcribe_audio_detailed(rec, short_ad, prefer_local=False)
        assert not res_short["ok"] and res_short["reason"] == "no_speech"

        # Offline SAPI fallback runs cleanly without crash
        pcm_silence = (np.zeros(16000, dtype=np.int16)).tobytes()
        sapi_out = transcribe_sapi_fallback(sr.AudioData(pcm_silence, 16000, 2))
        assert isinstance(sapi_out, str)
        print("SIMULATED STT TIMEOUT & SAPI FALLBACK PASSED")

        # ------------------------------------------------------------------
        # 4. SIMULATED SPEAKER IDENTIFICATION (PERSONALIZATION ONLY)
        # ------------------------------------------------------------------
        print("\n=== [SIMULATED] 4. SPEAKER IDENTIFICATION ===")
        prof_path = os.path.join(tmp_dir, "voice_profile.json")
        sp = SpeakerIdentifier(profile_path=prof_path)
        assert sp.identify(_make_voice_tone([(180, 0.6), (360, 0.3)]))["status"] == "unenrolled"

        owner_pcm = _make_voice_tone([(140, 0.6), (280, 0.35), (420, 0.2), (840, 0.1)])
        ok_enr, msg_enr = sp.enroll_sample(owner_pcm, sample_rate=16000)
        assert ok_enr, msg_enr

        id_owner = sp.identify(owner_pcm, sample_rate=16000)
        assert id_owner["status"] == "owner" and id_owner["is_owner"] is True
        assert id_owner["is_security_auth"] is False

        other_pcm = _make_voice_tone([(600, 0.5), (1800, 0.4), (3100, 0.3)])
        id_other = sp.identify(other_pcm, sample_rate=16000)
        assert id_other["status"] in ("other", "uncertain") and id_other["is_owner"] is not True
        assert id_other["is_security_auth"] is False
        print(f"SIMULATED SPEAKER ID PASSED -> owner_sim={id_owner['similarity']} other_sim={id_other['similarity']}")

        # ------------------------------------------------------------------
        # 5. SIMULATED DUPLICATE VOICE COMMAND PREVENTION
        # ------------------------------------------------------------------
        print("\n=== [SIMULATED] 5. DUPLICATE COMMAND PREVENTION ===")
        orig_ensure = vision._ensure_hud_worker_started
        orig_put = vision._hud_command_queue.put
        queued = []
        try:
            vision._ensure_hud_worker_started = lambda: None
            vision._hud_command_queue.put = lambda item: (queued.append(item), item[3].set() if len(item) > 3 and item[3] else None)
            vision._last_voice_text = ""
            vision._last_voice_ts = 0.0
            q1 = vision.submit_voice_command("Open Chrome!", timeout=1.0)
            q2 = vision.submit_voice_command("open chrome", timeout=1.0)  # duplicate within 1.8s
            assert q1 != "" and q2 == "", f"Expected duplicate suppression, got q1={q1}, q2={q2}"
            assert len(queued) == 1
        finally:
            vision._ensure_hud_worker_started = orig_ensure
            vision._hud_command_queue.put = orig_put
        print("SIMULATED DUPLICATE COMMAND PREVENTION PASSED")

        # ------------------------------------------------------------------
        # 6. SIMULATED CONTINUOUS CONVERSATION (NO REPEATED WAKE-WORD)
        # ------------------------------------------------------------------
        print("\n=== [SIMULATED] 6. CONTINUOUS CONVERSATION & CONTEXT ===")
        orig_speak = vision.speak
        orig_spoken = vision.context.spoken_responses_enabled
        try:
            vision.context.spoken_responses_enabled = False
            vision.speak = lambda *a, **kw: None
            vision.enter_active_mode()
            assert vision.conversation_mode is True
            # Verify enter_active_mode does not falsely report MICROPHONE ACTIVE before capture
            st_now = vision.get_vision_state()
            assert st_now != "listening"
            vision.exit_active_mode()
            assert vision.conversation_mode is False
        finally:
            vision.speak = orig_speak
            vision.context.spoken_responses_enabled = orig_spoken
        print("SIMULATED CONTINUOUS CONVERSATION STATE PASSED")

        print("\n[SUCCESS] All Phase 2 Voice Reliability tests PASSED!")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    run_phase2_voice_tests()
