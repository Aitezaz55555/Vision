"""
VISION Phase 1 Verification Suite (Tests 1-7)
Isolates memory/state writes into temporary paths so existing user memory data is untouched.
"""

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import vision
import interface

# Snapshot memory counts BEFORE tests
def snapshot_memory():
    conn = sqlite3.connect("data/vision_memory.db")
    mem_cnt = conn.execute("SELECT count(*) FROM memories").fetchone()[0]
    turn_cnt = conn.execute("SELECT count(*) FROM conversation_turns").fetchone()[0]
    conn.close()
    with open("data/memory.json", "r", encoding="utf-8") as f:
        d_mem = json.load(f)
    with open("memory.json", "r", encoding="utf-8") as f:
        r_mem = json.load(f)
    return {
        "db_memories": mem_cnt,
        "db_turns": turn_cnt,
        "data_notes": len(d_mem.get("notes", [])),
        "data_conv": len(d_mem.get("last_conversation", [])),
        "root_notes": len(r_mem.get("notes", [])),
    }


def run_tests():
    before_mem = snapshot_memory()
    print("[Snapshot BEFORE]", before_mem)

    tmp_dir = tempfile.mkdtemp(prefix="vision_p1_test_")
    orig_mem_file = vision.MEMORY_FILE
    orig_db_append = vision.db_append_turn
    orig_start_ollama = vision.start_ollama_service
    orig_check_ollama = vision.check_ollama_status
    orig_stream_tokens = vision.stream_ollama_tokens
    orig_speak_stream = vision.tts_manager.speak_stream
    orig_spoken = vision.context.spoken_responses_enabled
    orig_req_dir = interface.DATA_REQUESTS_DIR
    orig_state_json = vision.STATE_JSON_FILE
    orig_fallback_state = vision.FALLBACK_STATE_JSON
    orig_iface_state_json = interface.DATA_STATE_JSON

    try:
        # Isolate files to temp directory
        vision.MEMORY_FILE = os.path.join(tmp_dir, "memory.json")
        vision.db_append_turn = lambda *a, **kw: None
        vision.STATE_JSON_FILE = os.path.join(tmp_dir, "vision_state.json")
        vision.FALLBACK_STATE_JSON = os.path.join(tmp_dir, "fallback_state.json")
        interface.DATA_STATE_JSON = vision.STATE_JSON_FILE
        test_req_dir = os.path.join(tmp_dir, "requests")
        test_legacy_file = os.path.join(tmp_dir, "user_query.json")
        interface.DATA_REQUESTS_DIR = test_req_dir
        os.makedirs(test_req_dir, exist_ok=True)

        # Start poller on isolated directory
        poller = threading.Thread(
            target=vision.user_query_poller,
            kwargs={"requests_dir": test_req_dir, "legacy_query_file": test_legacy_file},
            daemon=True,
        )
        poller.start()
        time.sleep(0.15)

        def wait_for_state(target_req_id, timeout=5.0):
            t0 = time.time()
            while time.time() - t0 < timeout:
                if os.path.isfile(vision.STATE_JSON_FILE):
                    try:
                        with open(vision.STATE_JSON_FILE, "r", encoding="utf-8") as f:
                            st = json.load(f)
                        if st.get("request_id") == target_req_id and st.get("state") in ("response_ready", "error"):
                            return st
                    except Exception:
                        pass
                time.sleep(0.03)
            return None

        # ---------------------------------------------------------
        # TEST 5 (live Ollama check while server is stopped)
        # ---------------------------------------------------------
        print("\n=== TEST 5: Live Ollama Disconnected Diagnostic ===")
        vision.start_ollama_service = lambda: False  # do not auto-launch background server
        vision.context.spoken_responses_enabled = False
        diag_off = vision.check_ollama_status(auto_start=False)
        print("Live check_ollama_status:", diag_off)
        assert not diag_off["ok"] and diag_off["status"] == "connection_error"

        interface.submit_text_input("Hello Vision offline test")
        req_id_t5 = f"{interface._QUERY_SEQ:06d}"
        # Read actual request_id from last chat or wait for error state
        t0 = time.time()
        st5 = None
        while time.time() - t0 < 3.0:
            if os.path.isfile(vision.STATE_JSON_FILE):
                with open(vision.STATE_JSON_FILE, "r", encoding="utf-8") as f:
                    cand = json.load(f)
                if cand.get("state") == "error" and "Ollama" in cand.get("result", ""):
                    st5 = cand
                    break
            time.sleep(0.03)
        assert st5 is not None, "Expected Ollama connection error in HUD state"
        print("TEST 5 PASSED -> HUD state:", st5["state"], "| hud_status:", st5["hud_status"], "| result:", st5["result"])

        # ---------------------------------------------------------
        # TEST 1 & TEST 6: Recovery + Submit "Hello Vision"
        # ---------------------------------------------------------
        print("\n=== TEST 1 & 6: Restore Ollama (simulated ready) + Submit 'Hello Vision' ===")
        vision.check_ollama_status = lambda auto_start=True: {
            "ok": True, "status": "ok", "message": "Ollama ready", "models": ["llama3.2:1b"], "active_model": "llama3.2:1b"
        }
        vision.stream_ollama_tokens = lambda **kw: iter(["Hello Sir. ", "All systems are operational."])
        vision.context.spoken_responses_enabled = False

        prev_req = st5.get("request_id", "")
        interface.submit_text_input("Hello Vision")
        t0 = time.time()
        st1 = None
        while time.time() - t0 < 3.0:
            with open(vision.STATE_JSON_FILE, "r", encoding="utf-8") as f:
                cand = json.load(f)
            if cand.get("request_id") != prev_req and cand.get("state") == "response_ready":
                st1 = cand
                break
            time.sleep(0.03)
        assert st1 is not None and "Hello Sir." in st1["result"], f"Unexpected st1: {st1}"
        print("TEST 1 & 6 PASSED -> result:", st1["result"])

        # ---------------------------------------------------------
        # TEST 2: Simulate TTS Failure -> Text Response Still Appears
        # ---------------------------------------------------------
        print("\n=== TEST 2: TTS Failure Independence ===")
        vision.context.spoken_responses_enabled = True
        def failing_tts(gen):
            # Drain nothing or raise immediately
            raise RuntimeError("Simulated Pygame/Edge-TTS failure")
        vision.tts_manager.speak_stream = failing_tts
        vision.stream_ollama_tokens = lambda **kw: iter(["Text survives TTS failure."])

        prev_req = st1["request_id"]
        interface.submit_text_input("Test TTS failure")
        t0 = time.time()
        st2 = None
        while time.time() - t0 < 3.0:
            with open(vision.STATE_JSON_FILE, "r", encoding="utf-8") as f:
                cand = json.load(f)
            if cand.get("request_id") != prev_req and cand.get("state") == "response_ready" and cand.get("tts_error"):
                st2 = cand
                break
            time.sleep(0.03)
        assert st2 is not None and "Text survives TTS failure." in st2["result"], f"st2 failed: {st2}"
        assert "Simulated Pygame/Edge-TTS failure" in st2["tts_error"]
        print("TEST 2 PASSED -> result:", st2["result"], "| tts_error:", st2["tts_error"])

        # ---------------------------------------------------------
        # TEST 3: Sequential Rapid Submissions (No Overwrite/Loss)
        # ---------------------------------------------------------
        print("\n=== TEST 3: Sequential Rapid Submissions ===")
        vision.context.spoken_responses_enabled = False
        vision.tts_manager.last_error = ""
        received_prompts = []
        def echo_tokens(**kw):
            prompt_txt = kw["messages"][-1]["content"]
            received_prompts.append(prompt_txt)
            yield f"Reply to {prompt_txt}."
        vision.stream_ollama_tokens = echo_tokens

        for idx in range(1, 4):
            interface.submit_text_input(f"Sequential msg {idx}")
        time.sleep(0.6)
        assert received_prompts == ["Sequential msg 1", "Sequential msg 2", "Sequential msg 3"], f"Got {received_prompts}"
        print("TEST 3 PASSED -> All 3 sequential messages processed in order:", received_prompts)

        # ---------------------------------------------------------
        # TEST 4: Concurrent Submission While First Is Processing
        # ---------------------------------------------------------
        print("\n=== TEST 4: Submit Second Message While First Is Processing ===")
        order_log = []
        def slow_then_fast(**kw):
            prompt_txt = kw["messages"][-1]["content"]
            order_log.append(("start", prompt_txt))
            if "First slow" in prompt_txt:
                time.sleep(0.35)
            yield f"Done {prompt_txt}."
            order_log.append(("end", prompt_txt))
        vision.stream_ollama_tokens = slow_then_fast

        interface.submit_text_input("First slow message")
        time.sleep(0.08)  # First is mid-processing
        interface.submit_text_input("Second concurrent message")
        time.sleep(0.8)
        assert order_log == [
            ("start", "First slow message"),
            ("end", "First slow message"),
            ("start", "Second concurrent message"),
            ("end", "Second concurrent message"),
        ], f"Race detected! order_log={order_log}"
        print("TEST 4 PASSED -> Strict serialized execution:", order_log)

        # ---------------------------------------------------------
        # TEST 7: Memory Data Preservation
        # ---------------------------------------------------------
        print("\n=== TEST 7: Memory Data Preservation ===")
        after_mem = snapshot_memory()
        print("[Snapshot AFTER]", after_mem)
        assert before_mem == after_mem, f"Memory changed! before={before_mem} after={after_mem}"
        print("TEST 7 PASSED -> Zero memory records lost or modified.")

    finally:
        vision.MEMORY_FILE = orig_mem_file
        vision.db_append_turn = orig_db_append
        vision.start_ollama_service = orig_start_ollama
        vision.check_ollama_status = orig_check_ollama
        vision.stream_ollama_tokens = orig_stream_tokens
        vision.tts_manager.speak_stream = orig_speak_stream
        vision.context.spoken_responses_enabled = orig_spoken
        interface.DATA_REQUESTS_DIR = orig_req_dir
        vision.STATE_JSON_FILE = orig_state_json
        vision.FALLBACK_STATE_JSON = orig_fallback_state
        interface.DATA_STATE_JSON = orig_iface_state_json
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    run_tests()
