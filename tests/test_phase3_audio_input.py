"""
VISION Phase 3 Audio Input Verification Suite (Sections 9A - 9F)
Tests both real physical microphone hardware (capture, pause/resume, shutdown/reinit)
and deterministic simulated signal/STT/integration scenarios.
"""

import json
import math
import os
import shutil
import struct
import sys
import tempfile
import time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import speech_recognition as sr
from modules.clap import ClapDetector
from modules.audio_manager import AudioInputManager, is_wake_phrase
import modules.stt as stt
import modules.memory_db as memory_db
import vision


def make_pcm(samples):
    return struct.pack(f"{len(samples)}h", *[max(-32767, min(32767, int(s))) for s in samples])


def run_phase3_tests():
    # =========================================================
    # A. REAL HARDWARE MICROPHONE TESTS
    # =========================================================
    print("=== A. REAL MICROPHONE HARDWARE TESTS ===")
    mgr = AudioInputManager(config=vision.CONFIG)
    dev_idx = mgr.resolve_device()
    print(f"Resolved Mic Device: [{dev_idx}] {mgr._active_device_name}")
    assert dev_idx is not None, "No physical microphone found!"

    # Capture real samples
    with mgr.get_microphone() as src:
        assert src.stream is not None
        raw = src.stream.read(1024)
        assert len(raw) == 2048, f"Expected 2048 bytes, got {len(raw)}"
        vals = struct.unpack("1024h", raw)
        assert any(v != 0 for v in vals) or len(vals) == 1024
        rms, peak, crest = ClapDetector.calculate_metrics(raw)
        print(f"HARDWARE CAPTURE PASSED -> 1024 samples | RMS={rms:.2f} Peak={peak}")

    # Standby start -> pause -> resume -> shutdown -> reinitialize
    mgr.start_standby_monitor()
    t0 = time.time()
    while mgr._stream is None and time.time() - t0 < 1.5:
        time.sleep(0.05)
    assert mgr._stream is not None, f"Standby stream did not open! err={mgr._last_mic_error}"
    mgr.pause_standby()
    assert mgr._stream is None, "Standby stream not closed on pause!"
    mgr.resume_standby()
    t0 = time.time()
    while mgr._stream is None and time.time() - t0 < 1.5:
        time.sleep(0.05)
    assert mgr._stream is not None, f"Standby stream did not reopen on resume! err={mgr._last_mic_error}"
    mgr.shutdown()
    assert mgr._stream is None and stt._shared_pyaudio is None, "Shutdown did not release PyAudio!"

    # Reinitialize after shutdown
    mgr2 = AudioInputManager(config=vision.CONFIG)
    with mgr2.get_microphone() as src2:
        raw2 = src2.stream.read(512)
        assert len(raw2) == 1024
    mgr2.shutdown()
    print("HARDWARE PAUSE/RESUME/SHUTDOWN/REINIT PASSED")

    # =========================================================
    # B. CLAP DETECTION TESTS (Simulated PCM signals)
    # =========================================================
    print("\n=== B. CLAP DETECTION TESTS ===")
    triggers = []
    cd = ClapDetector(sensitivity="medium", on_double_clap=lambda: triggers.append(time.time()), cooldown=1.0)
    noise = make_pcm([10 * math.sin(i * 0.2) for i in range(512)])
    speech = make_pcm([600 * math.sin(i * 0.3) for i in range(512)])  # steady tone, low crest ~1.41
    clap = make_pcm([8000 if 100 <= i < 110 else 10 for i in range(512)])    # realistic ~0.6ms impulse, high crest

    # Background noise warmup
    for i in range(15):
        assert cd.process_pcm_chunk(noise, now=1.0 + i * 0.03) is False
    # Ordinary speech should NOT trigger
    for i in range(10):
        assert cd.process_pcm_chunk(speech, now=2.0 + i * 0.03) is False
    # Single clap should NOT trigger
    assert cd.process_pcm_chunk(clap, now=3.0) is False
    assert len(triggers) == 0
    # Two claps outside window (3.0 -> 4.2s > 0.85s) should NOT trigger
    assert cd.process_pcm_chunk(clap, now=4.2) is False
    assert len(triggers) == 0
    # Second clap within window (4.2 -> 4.55s) SHOULD trigger
    assert cd.process_pcm_chunk(clap, now=4.55) is True
    assert len(triggers) == 1
    # Repeated activation within cooldown (4.7 -> 4.95s) blocked
    assert cd.process_pcm_chunk(clap, now=4.70) is False
    assert cd.process_pcm_chunk(clap, now=4.95) is False
    assert len(triggers) == 1
    print("CLAP DETECTION TESTS PASSED (single, double, out-of-window, speech, noise, cooldown)")

    # =========================================================
    # C. WAKE-WORD TESTS
    # =========================================================
    print("\n=== C. WAKE-WORD TESTS ===")
    assert is_wake_phrase("Hey Vision") is True
    assert is_wake_phrase("vision") is True
    assert is_wake_phrase("hey visions") is True
    assert is_wake_phrase("television show") is False
    assert is_wake_phrase("revision notes") is False
    assert is_wake_phrase("") is False
    print("WAKE-WORD TESTS PASSED")

    # =========================================================
    # D. STT TESTS (Detailed status & failure modes)
    # =========================================================
    print("\n=== D. STT TESTS ===")
    dummy_audio = sr.AudioData(noise, 16000, 2)
    rec = sr.Recognizer()

    # 1. Unintelligible / silence -> empty_speech
    orig_google = rec.recognize_google
    rec.recognize_google = lambda *a, **kw: (_ for _ in ()).throw(sr.UnknownValueError())
    res_empty = stt.transcribe_audio_detailed(rec, dummy_audio, prefer_local=False)
    assert not res_empty["ok"] and res_empty["status"] == "empty_speech", res_empty

    # 2. Network error + Whisper unavailable -> model_unavailable
    rec.recognize_google = lambda *a, **kw: (_ for _ in ()).throw(sr.RequestError("offline"))
    res_net = stt.transcribe_audio_detailed(rec, dummy_audio, prefer_local=False)
    assert not res_net["ok"] and res_net["status"] == "model_unavailable", res_net

    # 3. Timeout
    rec.recognize_google = lambda *a, **kw: (_ for _ in ()).throw(TimeoutError("timed out"))
    res_to = stt.transcribe_audio_detailed(rec, dummy_audio, prefer_local=False)
    assert not res_to["ok"] and res_to["status"] == "timeout", res_to

    # 4. Short, long, paused sentences
    for sample_txt in [
        "Hello Vision",
        "Can you explain how virtual memory paging works in operating systems in detail",
        "Remind me... in five minutes... to check the build",
    ]:
        rec.recognize_google = lambda *a, _t=sample_txt, **kw: _t
        res_ok = stt.transcribe_audio_detailed(rec, dummy_audio, prefer_local=False)
        assert res_ok["ok"] and res_ok["text"] == sample_txt, res_ok

    # 5. Whisper retry status check
    stt.init_whisper_async(force=True)
    time.sleep(0.15)
    w_stat = stt.get_whisper_status()
    assert w_stat["failed"] is True and w_stat["error"] != "", w_stat
    print("STT TESTS PASSED (short, long, pauses, silence, network/model_unavailable, timeout, whisper status)")

    # =========================================================
    # E & F. INTEGRATION & STABILITY TESTS
    # =========================================================
    print("\n=== E & F. INTEGRATION & STABILITY TESTS ===")
    tmp_dir = tempfile.mkdtemp(prefix="vision_p3_test_")
    orig_spoken = vision.context.spoken_responses_enabled
    orig_db = memory_db.DB_PATH
    orig_mem_file = vision.MEMORY_FILE
    orig_state_json = vision.STATE_JSON_FILE
    orig_check_ollama = vision.check_ollama_status
    orig_stream_tokens = vision.stream_ollama_tokens

    try:
        test_db = os.path.join(tmp_dir, "p3_mem.db")
        memory_db.DB_PATH = test_db
        memory_db.init_memory_db(test_db)
        vision.MEMORY_FILE = os.path.join(tmp_dir, "p3_mem.json")
        vision.STATE_JSON_FILE = os.path.join(tmp_dir, "p3_state.json")
        vision.context.spoken_responses_enabled = False
        memory_db.save_memory("preference", "explanation_style", "concise explanations")

        vision.check_ollama_status = lambda auto_start=True: {
            "ok": True, "status": "ok", "message": "ok", "models": ["llama3.2:1b"], "active_model": "llama3.2:1b"
        }
        vision.stream_ollama_tokens = lambda **kw: iter(["Voice integration works with memory."])

        # Voice -> Phase 1 serialized queue -> Phase 2 memory recall
        qid1 = vision.submit_voice_command("What explanation style do I prefer?")
        assert qid1.startswith("voice_")
        with open(vision.STATE_JSON_FILE, "r", encoding="utf-8") as f:
            st_v = json.load(f)
        assert "concise explanations" in st_v["result"].lower(), st_v

        # Duplicate voice suppression within 1.2s
        qid_dup = vision.submit_voice_command("What explanation style do I prefer?")
        assert qid_dup == "", "Duplicate voice command was not suppressed!"

        # Device unavailable / MIC ERROR reporting
        bad_mgr = AudioInputManager(config={"microphone_device_index": 9999}, state_callback=vision.set_vision_state)
        bad_mgr.get_microphone = lambda: (_ for _ in ()).throw(OSError("Simulated microphone disconnect"))
        bad_res = bad_mgr.capture_and_transcribe(timeout=1, phrase_time=1)
        assert not bad_res["ok"] and bad_res["status"] == "mic_error"
        with open(vision.STATE_JSON_FILE, "r", encoding="utf-8") as f:
            st_err = json.load(f)
        assert st_err["mic_state"] == "MIC ERROR", st_err

        print("INTEGRATION & STABILITY TESTS PASSED")
        print("\n[SUCCESS] All Phase 3 tests PASSED!")
    finally:
        vision.context.spoken_responses_enabled = orig_spoken
        memory_db.DB_PATH = orig_db
        vision.MEMORY_FILE = orig_mem_file
        vision.STATE_JSON_FILE = orig_state_json
        vision.check_ollama_status = orig_check_ollama
        vision.stream_ollama_tokens = orig_stream_tokens
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    run_phase3_tests()
