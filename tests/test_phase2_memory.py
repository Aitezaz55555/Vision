"""
VISION Phase 2 Memory Verification Suite (Tests 1-10)
Uses an isolated disposable SQLite DB & JSON file in a temp directory
so real user memories are never modified.
"""

import json
import os
import shutil
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import modules.memory_db as memory_db
import modules.chat as chat
import vision


def snapshot_real_data():
    conn = sqlite3.connect("data/vision_memory.db")
    mem_cnt = conn.execute("SELECT count(*) FROM memories").fetchone()[0]
    turn_cnt = conn.execute("SELECT count(*) FROM conversation_turns").fetchone()[0]
    conn.close()
    with open("data/memory.json", "r", encoding="utf-8") as f:
        d_mem = json.load(f)
    return {"db_memories": mem_cnt, "db_turns": turn_cnt, "data_notes": len(d_mem.get("notes", []))}


def run_phase2_tests():
    real_before = snapshot_real_data()
    print("[Real Data BEFORE]", real_before)

    # 1. Verify backup integrity on real stores (non-destructive)
    bkp = memory_db.backup_memory_stores()
    print("[Backup Check]", bkp)
    assert bkp["verified"] is True, "Backup integrity check failed!"

    tmp_dir = tempfile.mkdtemp(prefix="vision_p2_test_")
    orig_db_path = memory_db.DB_PATH
    orig_mem_file = vision.MEMORY_FILE
    orig_spoken = vision.context.spoken_responses_enabled
    orig_check_ollama = vision.check_ollama_status
    orig_stream_tokens = vision.stream_ollama_tokens

    try:
        test_db = os.path.join(tmp_dir, "test_vision_memory.db")
        test_json = os.path.join(tmp_dir, "test_memory.json")
        with open(test_json, "w", encoding="utf-8") as f:
            json.dump({"name": "", "notes": [], "last_conversation": []}, f)

        memory_db.DB_PATH = test_db
        memory_db.init_memory_db(test_db)
        vision.MEMORY_FILE = test_json
        vision.context.spoken_responses_enabled = False
        vision.context.turns.clear()
        vision.context.clear_confirmation()

        # TEST 1 — NEW MEMORY
        print("\n=== TEST 1: NEW MEMORY ===")
        vision.process_command("Remember that I prefer concise explanations.", input_method="text")
        val = memory_db.get_memory("explanation_style", "preference")
        assert val == "concise explanations", f"Expected 'concise explanations', got {val}"
        print("TEST 1 PASSED -> stored:", val)

        # TEST 2 — RETRIEVAL
        print("\n=== TEST 2: RETRIEVAL ===")
        vision.process_command("What explanation style do I prefer?", input_method="text")
        with open(vision.STATE_JSON_FILE, "r", encoding="utf-8") as f:
            st2 = json.load(f)
        assert "concise explanations" in st2["result"].lower(), f"Unexpected retrieval result: {st2}"
        print("TEST 2 PASSED -> retrieved:", st2["result"])

        # TEST 3 — UPDATE
        print("\n=== TEST 3: UPDATE ===")
        vision.process_command("I now prefer detailed explanations.", input_method="text")
        val3 = memory_db.get_memory("explanation_style", "preference")
        all_prefs = memory_db.list_all_memories("preference")
        assert val3 == "detailed explanations", f"Expected updated 'detailed explanations', got {val3}"
        assert len(all_prefs) == 1, f"Expected 1 active preference, got {all_prefs}"
        hist3 = memory_db.get_memory_history(limit=5)
        assert any(h["change_type"] == "updated" and h["old_value"] == "concise explanations" for h in hist3)
        print("TEST 3 PASSED -> updated to:", val3, "| active prefs count:", len(all_prefs))

        # TEST 4 — DUPLICATE PREVENTION
        print("\n=== TEST 4: DUPLICATE PREVENTION ===")
        vision.process_command("Remember that I prefer detailed explanations.", input_method="text")
        all_prefs4 = memory_db.list_all_memories("preference")
        assert len(all_prefs4) == 1, f"Duplicate created! {all_prefs4}"
        print("TEST 4 PASSED -> active prefs count remains:", len(all_prefs4))

        # TEST 5 — PERSISTENCE (Simulate restart by clearing in-memory context & re-initializing)
        print("\n=== TEST 5: PERSISTENCE ACROSS RESTART ===")
        vision.context.turns.clear()
        memory_db.init_memory_db(test_db)
        persisted = memory_db.get_memory("explanation_style", "preference")
        assert persisted == "detailed explanations", f"Lost after restart: {persisted}"
        print("TEST 5 PASSED -> persisted across simulated restart:", persisted)

        # TEST 6 — CORRECTION
        print("\n=== TEST 6: CORRECTION ===")
        vision.process_command("My project uses Python 3.13.", input_method="text")
        assert memory_db.get_memory("python_version", "project") == "Python 3.13"
        vision.process_command("I actually use Python 3.14, not Python 3.13.", input_method="text")
        py_ver = memory_db.get_memory("python_version", "project")
        assert py_ver == "Python 3.14", f"Expected 'Python 3.14', got {py_ver}"
        hist6 = memory_db.get_memory_history(limit=5)
        assert any(h["change_type"] == "corrected" and h["new_value"] == "Python 3.14" for h in hist6)
        print("TEST 6 PASSED -> corrected to:", py_ver)

        # TEST 7 — FORGET
        print("\n=== TEST 7: FORGET ===")
        vision.process_command("Forget my explanation preference.", input_method="text")
        assert memory_db.get_memory("explanation_style", "preference") is None
        relevant_after = memory_db.retrieve_relevant_memories("What explanation style do I prefer?")
        assert not any(m["key"] == "explanation_style" for m in relevant_after)
        print("TEST 7 PASSED -> explanation preference removed from active retrieval.")

        # TEST 8 — CLEAR ALL (with confirmation)
        print("\n=== TEST 8: CLEAR ALL (with confirmation) ===")
        vision.process_command("Clear all memories", input_method="text")
        assert vision.context.has_pending_confirmation(), "Expected confirmation prompt before bulk clear!"
        assert len(memory_db.list_all_memories()) > 0, "Should not clear before confirmation!"
        vision.process_command("yes", input_method="text")
        assert len(memory_db.list_all_memories()) == 0, "SQLite memories not cleared!"
        with open(test_json, "r", encoding="utf-8") as f:
            jdata = json.load(f)
        assert jdata["notes"] == [] and jdata["name"] == "", f"JSON not cleared: {jdata}"
        print("TEST 8 PASSED -> confirmation required, then SQLite & JSON cleared consistently.")

        # TEST 9 — NORMAL CHAT (No unnecessary memory creation)
        print("\n=== TEST 9: NORMAL CHAT ===")
        vision.check_ollama_status = lambda auto_start=True: {
            "ok": True, "status": "ok", "message": "ok", "models": ["llama3.2:1b"], "active_model": "llama3.2:1b"
        }
        vision.stream_ollama_tokens = lambda **kw: iter(["Gravity is a fundamental force of attraction."])
        count_before_chat = len(memory_db.list_all_memories())
        vision.process_command("What is gravity?", input_method="text")
        count_after_chat = len(memory_db.list_all_memories())
        assert count_before_chat == count_after_chat, "Normal question created unnecessary memory!"
        print("TEST 9 PASSED -> normal chat completed without creating memories.")

        # TEST 10 — MEMORY FAILURE (Chat remains functional)
        print("\n=== TEST 10: MEMORY FAILURE GRACEFUL DEGRADATION ===")
        orig_build_prompt = memory_db.build_memory_context_prompt
        def broken_mem(*a, **kw):
            raise sqlite3.OperationalError("Simulated SQLite corruption")
        memory_db.build_memory_context_prompt = broken_mem
        try:
            mode, msgs = chat.prepare_chat_messages("Show me a Java program.", vision.context, {"name": "", "notes": []})
            assert len(msgs) >= 2 and msgs[-1]["content"] == "Show me a Java program."
            print("TEST 10 PASSED -> prepare_chat_messages succeeded despite simulated SQLite failure.")
        finally:
            memory_db.build_memory_context_prompt = orig_build_prompt

        # Verify sensitive blocking
        ok_sec, act_sec = memory_db.save_memory_detailed("personal", "api_key", "sk-1234567890abcdefghijklmnop")
        assert not ok_sec and act_sec == "blocked", "Sensitive API key was not blocked!"
        print("BONUS CHECK PASSED -> Sensitive API key blocked.")

        # Verify real user data untouched
        real_after = snapshot_real_data()
        print("\n[Real Data AFTER]", real_after)
        assert real_before == real_after, f"Real user data changed! {real_before} != {real_after}"
        print("[SUCCESS] All 10 Phase 2 tests PASSED with zero impact to real user data!")

    finally:
        memory_db.DB_PATH = orig_db_path
        vision.MEMORY_FILE = orig_mem_file
        vision.context.spoken_responses_enabled = orig_spoken
        vision.check_ollama_status = orig_check_ollama
        vision.stream_ollama_tokens = orig_stream_tokens
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    run_phase2_tests()
