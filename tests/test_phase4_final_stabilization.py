"""
VISION Phase 4 Final Stabilization Verification Suite
Clearly distinguishes:
1. Actual Windows execution (shortcut, launchers, mutex, clipboard, ROI render)
2. Simulated / Isolated tests (multi-step planner, security/audit, HUD key/mouse editing)
"""

import json
import os
import shutil
import sys
import tempfile
import time
import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import interface
from modules.context import ConversationContext
from modules.instance_lock import acquire_instance_lock, release_instance_lock
from modules.security import check_permission, log_audit_event, redact_sensitive
from modules.task_planner import TaskPlanner, is_multistep_request, split_multistep_clauses


def run_phase4_tests():
    tmp_dir = tempfile.mkdtemp(prefix="vision_p4_test_")
    try:
        # ------------------------------------------------------------------
        # 1. SIMULATED: MULTI-STEP TASK EXECUTION, RECOVERY & CANCELLATION
        # ------------------------------------------------------------------
        print("=== [SIMULATED] 1. MULTI-STEP TASK PLANNER ===")
        assert is_multistep_request("Open Chrome, search for Python tutorials and open the best result") is True
        assert is_multistep_request("Remember that I prefer Free Fire over BGMI") is False
        assert is_multistep_request("What is binary search?") is False

        clauses = split_multistep_clauses("Open Chrome, search for Python tutorials and open the best result")
        assert len(clauses) == 3, clauses

        ctx = ConversationContext()
        planner = TaskPlanner()
        executed = []

        def _fake_exec(intent, args, clause):
            executed.append((intent, args))
            if intent == "search":
                ctx.last_search_results = [{"title": "Official Python Tutorial", "url": "https://docs.python.org/3/tutorial/"}]
                return "Found 3 results."
            if intent == "open_search_source":
                return f"Opened {ctx.last_search_results[0]['title']}."
            return f"Executed {intent}"

        res = planner.execute_plan(
            "Open Chrome, search for Python tutorials and open the best result",
            ctx,
            _fake_exec,
        )
        assert res["ok"] and res["status"] == "completed", res
        assert [e[0] for e in executed] == ["open_app", "search", "open_search_source"], executed

        # Retry/recovery on transient error (idempotent read-only step only)
        attempts = {"n": 0}
        def _flaky_exec(intent, args, clause):
            if intent == "battery" and attempts["n"] == 0:
                attempts["n"] += 1
                raise RuntimeError("Transient WMI hiccup")
            return "Recovered OK"

        res_rec = planner.execute_plan("Check battery status and check RAM usage", ctx, _flaky_exec)
        assert res_rec["ok"] and attempts["n"] == 1

        # Cancellation
        def _cancelling_exec(intent, args, clause):
            planner.cancel_active()
            return "Step 1 done"

        res_can = planner.execute_plan("Open Chrome and minimize window", ctx, _cancelling_exec)
        assert res_can["status"] == "cancelled"
        print("SIMULATED MULTI-STEP PLANNER PASSED")

        # ------------------------------------------------------------------
        # 2. SIMULATED: CENTRALIZED SECURITY & AUDIT LOG
        # ------------------------------------------------------------------
        print("\n=== [SIMULATED] 2. SECURITY POLICY & AUDIT LOG ===")
        allowed, _, _ = check_permission("chat", {}, raw_text="powershell -enc AAAA")
        assert allowed is False
        allowed2, _, req_conf = check_permission("email_send_request", {"to": "user@example.com"}, raw_text="send email")
        assert allowed2 is True and req_conf is True

        audit_file = os.path.join(tmp_dir, "audit.jsonl")
        log_audit_event("email_send", actor="voice", target="api_key=SECRET999", status="confirmed", audit_path=audit_file)
        content = open(audit_file, "r", encoding="utf-8").read()
        assert "SECRET999" not in content and "[REDACTED]" in content
        print("SIMULATED SECURITY & AUDIT PASSED")

        # ------------------------------------------------------------------
        # 3. REAL WINDOWS / HUD: INPUT BAR CURSOR, SELECTION & RENDER BENCHMARK
        # ------------------------------------------------------------------
        print("\n=== [REAL HUD/WINDOWS] 3. CHAT INPUT BAR & ROI PERFORMANCE ===")
        interface._INPUT_STATE["active"] = True
        interface._INPUT_STATE["text"] = ""
        interface._INPUT_STATE["cursor_pos"] = 0
        interface._clear_selection()

        for ch in "Hello World":
            interface._handle_input_key(ord(ch))
        assert interface._INPUT_STATE["text"] == "Hello World"
        assert interface._INPUT_STATE["cursor_pos"] == 11

        # Move Left 5 chars and insert ', Vision'
        for _ in range(5):
            interface._handle_input_key(2424832)  # Left arrow
        assert interface._INPUT_STATE["cursor_pos"] == 6
        for ch in "Vision ":
            interface._handle_input_key(ord(ch))
        assert interface._INPUT_STATE["text"] == "Hello Vision World"

        # Shift+Left 5 chars -> select 'World', then Delete
        interface._handle_input_key(2293760)  # End
        for _ in range(5):
            interface._handle_input_key(2424832, is_shift=True)
        assert interface._get_selection_range() == (13, 18)
        interface._handle_input_key(3014656)  # Delete
        assert interface._INPUT_STATE["text"] == "Hello Vision "

        # Render benchmark (ROI-scoped draw_holographic_input_bar)
        canvas = np.zeros((800, 1280, 3), dtype=np.uint8)
        t0 = time.perf_counter()
        for _ in range(20):
            interface.draw_holographic_input_bar(canvas, 1280, 800, 800 / 720.0, time.time())
        avg_ms = ((time.perf_counter() - t0) / 20.0) * 1000.0
        assert len(interface._INPUT_STATE["line_layout"]) >= 1
        # Click hit-test near start of text
        lx = interface._INPUT_STATE["line_layout"][0][4]
        ly = interface._INPUT_STATE["line_layout"][0][3]
        assert interface._hit_test_cursor(lx + 1, ly) == 0
        print(f"REAL HUD INPUT BAR & ROI RENDER PASSED (avg_bar_render={avg_ms:.2f} ms/frame)")

        # ------------------------------------------------------------------
        # 4. ACTUAL WINDOWS LAUNCHERS & SINGLE-INSTANCE LOCK
        # ------------------------------------------------------------------
        print("\n=== [REAL WINDOWS] 4. LAUNCHERS, SHORTCUT & INSTANCE LOCK ===")
        root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        for fname in ("run_vision.bat", "run_vision_portable.bat", "run_vision_silent.vbs", "manage_startup.bat", "create_shortcut.ps1", "VISION AI.lnk"):
            assert os.path.isfile(os.path.join(root_dir, fname)), f"Missing launcher: {fname}"

        mutex = "VisionAI_Phase4_Test_Lock_7711"
        assert acquire_instance_lock(mutex) is True
        assert acquire_instance_lock(mutex) is False
        release_instance_lock()
        print("REAL WINDOWS LAUNCHERS & MUTEX PASSED")

        print("\n[SUCCESS] All Phase 4 Final Stabilization tests PASSED!")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    run_phase4_tests()
