"""
VISION Phase 4 TTS, Speaker Playback, Cleanup & Interruption Verification Suite
Tests real Edge-TTS, real offline Windows SAPI synthesis, real Pygame mixer playback,
and simulated failure/timeout/interruption/integration scenarios.
"""

import json
import os
import shutil
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import modules.tts_stream as tts_stream
from modules.tts_stream import StreamingTTSManager, synthesize_sapi_direct
import modules.memory_db as memory_db
import vision


def run_phase4_tests():
    states_seen = []
    def rec_state(state, text="", result="", tts_state="", error=""):
        states_seen.append((state, tts_state, error))

    mgr = StreamingTTSManager(
        voice="en-US-ChristopherNeural",
        edge_timeout=6.0,
        state_callback=rec_state,
    )

    try:
        # =========================================================
        # A. SPEECH GENERATION TESTS
        # =========================================================
        print("=== A. SPEECH GENERATION TESTS ===")
        # 1. Empty response
        interrupted, txt = mgr.speak_text("   ")
        assert not interrupted and txt == ""

        # 2. Offline SAPI direct synthesis (on worker thread to test CoInitialize!)
        sapi_path = mgr._create_temp_audio_file(".wav")
        ok_holder = {}
        t_sapi = threading.Thread(target=lambda: ok_holder.setdefault("ok", synthesize_sapi_direct("Offline SAPI test.", sapi_path)))
        t_sapi.start()
        t_sapi.join(timeout=5.0)
        assert ok_holder.get("ok") is True and os.path.getsize(sapi_path) > 1000
        assert mgr._cleanup_temp_file(sapi_path) is True
        assert not os.path.exists(sapi_path)
        print("A1. SAPI worker-thread COM synthesis & cleanup PASSED")

        # 3. Short & Long response (real Edge-TTS if online, or SAPI fallback)
        states_seen.clear()
        interrupted, spoken = mgr.speak_text("Short test. Second sentence for streaming.")
        assert not interrupted and "Short test." in spoken and "Second sentence" in spoken
        assert len(mgr.active_temp_files) == 0, f"Leaked temp files: {mgr.active_temp_files}"
        print(f"A2/B1/C1. Real short multi-sentence playback & cleanup PASSED (states={len(states_seen)})")

        # 4. Network / Edge-TTS unavailable -> falls back to offline SAPI automatically
        orig_has_edge = tts_stream.HAS_EDGE
        tts_stream.HAS_EDGE = False
        try:
            interrupted, spoken_off = mgr.speak_text("Offline fallback playback test.")
            assert not interrupted and "Offline fallback" in spoken_off
            assert len(mgr.active_temp_files) == 0
        finally:
            tts_stream.HAS_EDGE = orig_has_edge
        print("A3. Network/Edge-TTS unavailable -> SAPI fallback PASSED")

        # 5. All TTS engines unavailable -> sets last_error & TTS ERROR cleanly
        orig_synth = mgr._synthesize_sentence
        mgr._synthesize_sentence = lambda s: None
        try:
            states_seen.clear()
            interrupted, spoken_fail = mgr.speak_text("This cannot synthesize.")
            assert not interrupted and spoken_fail == "This cannot synthesize."
            assert mgr.last_error != ""
            assert any(st == "tts_error" for st, _, _ in states_seen), states_seen
        finally:
            mgr._synthesize_sentence = orig_synth
        print("A4. All TTS engines unavailable -> TTS ERROR reported, text preserved PASSED")

        # =========================================================
        # B. PLAYBACK FAILURE & DEVICE TESTS
        # =========================================================
        print("\n=== B. PLAYBACK FAILURE & RECOVERY TESTS ===")
        orig_play = mgr._play_single_file
        mgr._play_single_file = lambda fp, sentence="": False
        try:
            states_seen.clear()
            interrupted, spoken_pf = mgr.speak_text("Playback failure test.")
            assert not interrupted and spoken_pf == "Playback failure test."
            assert len(mgr.active_temp_files) == 0
            assert any(st == "tts_error" for st, _, _ in states_seen), states_seen
        finally:
            mgr._play_single_file = orig_play
        print("B2. Playback failure recovery & cleanup PASSED")

        # =========================================================
        # D. INTERRUPTION / BARGE-IN TESTS
        # =========================================================
        print("\n=== D. INTERRUPTION / BARGE-IN TESTS ===")
        def slow_gen():
            yield "First long sentence to be interrupted immediately."
            yield "Second sentence that must not play after interruption."
            yield "Third sentence that must not play."

        def interrupt_soon():
            time.sleep(0.35)
            mgr.interrupt(reason="test_barge_in")

        t_int = threading.Thread(target=interrupt_soon, daemon=True)
        t_int.start()
        was_int, _ = mgr.speak_stream(slow_gen())
        assert was_int is True, "Expected speak_stream to report interrupted!"
        assert len(mgr.active_temp_files) == 0, f"Temp files left after interrupt: {mgr.active_temp_files}"

        # Immediately speak again after interruption
        was_int2, spoken2 = mgr.speak_text("Fresh utterance after interruption.")
        assert not was_int2 and "Fresh utterance" in spoken2
        assert len(mgr.active_temp_files) == 0
        print("D1/C2. Interruption, temp cleanup, and immediate re-speak PASSED")

        # =========================================================
        # E. INTEGRATION WITH PHASE 1, 2, 3
        # =========================================================
        print("\n=== E. INTEGRATION WITH PHASE 1, 2, 3 ===")
        tmp_dir = tempfile.mkdtemp(prefix="vision_p4_test_")
        orig_db = memory_db.DB_PATH
        orig_mem = vision.MEMORY_FILE
        orig_state = vision.STATE_JSON_FILE
        orig_spoken = vision.context.spoken_responses_enabled
        orig_check_ollama = vision.check_ollama_status
        orig_stream_tokens = vision.stream_ollama_tokens
        orig_speak_stream = vision.tts_manager.speak_stream
        try:
            test_db = os.path.join(tmp_dir, "p4.db")
            memory_db.DB_PATH = test_db
            memory_db.init_memory_db(test_db)
            vision.MEMORY_FILE = os.path.join(tmp_dir, "p4.json")
            vision.STATE_JSON_FILE = os.path.join(tmp_dir, "p4_state.json")
            vision.context.spoken_responses_enabled = True
            vision.check_ollama_status = lambda auto_start=True: {
                "ok": True, "status": "ok", "message": "ok", "models": ["llama3.2:1b"], "active_model": "llama3.2:1b"
            }
            vision.stream_ollama_tokens = lambda **kw: iter(["Integration text survives TTS failure."])
            vision.tts_manager.speak_stream = lambda gen: (_ for _ in ()).throw(RuntimeError("Simulated TTS crash"))

            vision.process_command("Hello Vision", input_method="text", request_id="p4_req_1")
            with open(vision.STATE_JSON_FILE, "r", encoding="utf-8") as f:
                st_int = json.load(f)
            assert "Integration text survives TTS failure." in st_int["result"], st_int
            assert "Simulated TTS crash" in st_int["tts_error"], st_int
            print("E1. Typed message -> AI text preserved despite TTS failure PASSED")
        finally:
            memory_db.DB_PATH = orig_db
            vision.MEMORY_FILE = orig_mem
            vision.STATE_JSON_FILE = orig_state
            vision.context.spoken_responses_enabled = orig_spoken
            vision.check_ollama_status = orig_check_ollama
            vision.stream_ollama_tokens = orig_stream_tokens
            vision.tts_manager.speak_stream = orig_speak_stream
            shutil.rmtree(tmp_dir, ignore_errors=True)

        # =========================================================
        # F. SHUTDOWN DURING PLAYBACK
        # =========================================================
        print("\n=== F. SHUTDOWN CLEANUP TEST ===")
        mgr.shutdown()
        assert mgr._shutdown_requested is True
        assert len(mgr.active_temp_files) == 0
        print("F1. Shutdown cleanup PASSED")

        print("\n[SUCCESS] All Phase 4 tests PASSED!")
    finally:
        if not mgr._shutdown_requested:
            mgr.shutdown()


if __name__ == "__main__":
    run_phase4_tests()
