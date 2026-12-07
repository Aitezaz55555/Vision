"""
VISION Third Repair Verification Suite
Tests all 5 areas from the third repair pass:
1. WhatsApp routing & capability permissions (permitted + denied)
2. Windows Startup VBS (--background, .venv only, WriteLog, no system fallback)
3. Genuine monotonic confirmation timeout (injectable clock, never executes after expiry)
4. Restart/shutdown outcome verification (nonzero exit, timeout, exception, no retry)
5. Strict outcome classification (structured precedence, ambiguous -> uncertain)
"""

import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import modules.startup as startup_mod
import modules.system as system_mod
import vision
from modules.context import ConversationContext
from modules.router import match_deterministic_intent
from modules.security import check_permission
from modules.task_planner import IDEMPOTENT_READ_ONLY_INTENTS, TaskPlanner, classify_executor_outcome


def run_third_repair_tests():
    # ------------------------------------------------------------------
    # 1. WHATSAPP ROUTING & PERMISSIONS
    # ------------------------------------------------------------------
    print("=== [SOFTWARE] 1. WHATSAPP ROUTING & PERMISSIONS ===")
    ctx = ConversationContext()

    r_call = match_deterministic_intent("call Ali on WhatsApp", ctx)
    assert r_call[0] == "whatsapp_call", r_call
    ok_c, _, conf_c = check_permission(r_call[0], r_call[1], "call Ali on WhatsApp")
    assert ok_c is True and conf_c is True

    r_msg = match_deterministic_intent("send Ali a message saying Hello there", ctx)
    assert r_msg[0] == "whatsapp_message", r_msg
    ok_m, _, conf_m = check_permission(r_msg[0], r_msg[1], "send Ali a message saying Hello there")
    assert ok_m is True and conf_m is True

    r_chat = match_deterministic_intent("open WhatsApp chat with Ali", ctx)
    assert r_chat[0] == "whatsapp_open_chat", r_chat
    ok_o, _, conf_o = check_permission(r_chat[0], r_chat[1], "open WhatsApp chat with Ali")
    assert ok_o is True and conf_o is False

    # Denied / malformed cases
    assert check_permission("whatsapp_call", {"contact": ""}, "call")[0] is False
    assert check_permission("whatsapp_call", {"contact": "Ali && calc"}, "call")[0] is False
    assert check_permission("whatsapp_message", {"contact": "Ali", "message": ""}, "msg")[0] is False
    assert check_permission("whatsapp_open_chat", {"contact": ""}, "open")[0] is False
    assert check_permission("whatsapp_unknown", {"contact": "Ali"}, "wa")[0] is False

    # execute_intent arms confirmation without calling external WhatsApp send
    orig_speak = vision.speak
    orig_ctx = vision.context
    try:
        vision.speak = lambda *a, **kw: None
        test_ctx = ConversationContext()
        vision.context = test_ctx
        out_m = vision.execute_intent("whatsapp_message", {"contact": "Ali", "message": "Hello"}, "send whatsapp")
        assert "confirm" in out_m.lower() and test_ctx.has_pending_confirmation()
    finally:
        vision.speak = orig_speak
        vision.context = orig_ctx
    print("SOFTWARE WHATSAPP ROUTING & PERMISSIONS PASSED")

    # ------------------------------------------------------------------
    # 2. WINDOWS STARTUP LAUNCHER (--background, .venv only, WriteLog)
    # ------------------------------------------------------------------
    print("\n=== [SOFTWARE] 2. WINDOWS STARTUP LAUNCHER ===")
    tmp_dir = tempfile.mkdtemp(prefix="vision_startup_p3_")
    try:
        ok_en, _ = startup_mod.enable_startup(override_dir=tmp_dir)
        assert ok_en is True
        st_vbs = open(startup_mod.get_startup_vbs_path(override_dir=tmp_dir), "r", encoding="utf-8").read()
        assert "--background" in st_vbs
        assert "WriteLog" in st_vbs
        assert "data\\logs\\launcher.log" in st_vbs
        assert 'pythonwExe = "pythonw.exe"' not in st_vbs
        assert "WScript.Quit 1" in st_vbs

        # Ensure project run_vision_silent.vbs was NOT overwritten with an outdated template
        proj_vbs = open(os.path.join(startup_mod.get_project_root(), "run_vision_silent.vbs"), "r", encoding="utf-8").read()
        assert "WriteLog" in proj_vbs and "WScript.Arguments" in proj_vbs and 'pythonwExe = "pythonw.exe"' not in proj_vbs
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    print("SOFTWARE WINDOWS STARTUP LAUNCHER PASSED")

    # ------------------------------------------------------------------
    # 3. GENUINE MONOTONIC CONFIRMATION TIMEOUT (INJECTABLE CLOCK)
    # ------------------------------------------------------------------
    print("\n=== [SIMULATED] 3. MONOTONIC CONFIRMATION TIMEOUT ===")
    now_val = [100.0]
    clk_ctx = ConversationContext(clock=lambda: now_val[0])
    planner = TaskPlanner()

    executed_after_timeout = {"called": False}
    orig_speak = vision.speak
    orig_ctx = vision.context
    orig_exec_sh = vision.execute_shutdown
    orig_planner = vision.get_task_planner
    try:
        vision.speak = lambda *a, **kw: None
        vision.context = clk_ctx
        vision.get_task_planner = lambda: planner
        vision.execute_shutdown = lambda *a, **kw: (executed_after_timeout.__setitem__("called", True) or (True, "ok"))

        # Arm confirmation step in planner
        res_arm = planner.execute_plan(
            "Restart my PC, then minimize window",
            clk_ctx,
            lambda i, a, c: (clk_ctx.set_confirmation("restart", {}, "Confirm restart?", timeout_sec=30.0) or "Confirm restart?"),
        )
        assert res_arm["status"] == "awaiting_confirmation"
        now_val[0] = 125.0
        assert clk_ctx.has_pending_confirmation() is True

        # Advance past 30s deadline
        now_val[0] = 135.0
        vision.process_command("yes", input_method="text", request_id="timeout_test")
        assert executed_after_timeout["called"] is False, "Protected action MUST NOT execute after timeout!"
        assert planner.paused_task is None, "Expired task must not remain resumable/skippable!"
    finally:
        vision.speak = orig_speak
        vision.context = orig_ctx
        vision.execute_shutdown = orig_exec_sh
        vision.get_task_planner = orig_planner
    print("SIMULATED MONOTONIC CONFIRMATION TIMEOUT PASSED")

    # ------------------------------------------------------------------
    # 4. RESTART / SHUTDOWN OUTCOME VERIFICATION (MOCKED SUBPROCESS)
    # ------------------------------------------------------------------
    print("\n=== [SIMULATED] 4. RESTART / SHUTDOWN OUTCOME VERIFICATION ===")
    assert "restart_request" not in IDEMPOTENT_READ_ONLY_INTENTS
    assert "shutdown_request" not in IDEMPOTENT_READ_ONLY_INTENTS

    orig_run = system_mod.subprocess.run
    try:
        class _FakeProc:
            def __init__(self, rc, err=""):
                self.returncode = rc
                self.stderr = err
                self.stdout = ""

        system_mod.subprocess.run = lambda *a, **kw: _FakeProc(1, "Access denied")
        ok_nz, msg_nz = system_mod.execute_shutdown(restart=True)
        assert ok_nz is False and "failed" in msg_nz.lower(), msg_nz

        def _timeout_run(*a, **kw):
            raise subprocess.TimeoutExpired(cmd="shutdown", timeout=5)

        system_mod.subprocess.run = _timeout_run
        ok_to, msg_to = system_mod.execute_shutdown(restart=True)
        assert ok_to is False and "timed out" in msg_to.lower(), msg_to

        system_mod.subprocess.run = lambda *a, **kw: _FakeProc(0)
        ok_0, msg_0 = system_mod.execute_shutdown(restart=True)
        assert ok_0 is True and "restarting" in msg_0.lower(), msg_0
    finally:
        system_mod.subprocess.run = orig_run
    print("SIMULATED RESTART / SHUTDOWN OUTCOME VERIFICATION PASSED")

    # ------------------------------------------------------------------
    # 5. STRICT OUTCOME CLASSIFICATION
    # ------------------------------------------------------------------
    print("\n=== [SOFTWARE] 5. STRICT OUTCOME CLASSIFICATION ===")
    assert classify_executor_outcome({"ok": True, "message": "Anything"})[0] == "completed"
    assert classify_executor_outcome({"ok": False, "message": "Anything"})[0] == "failed"
    assert classify_executor_outcome({"ok": True, "status": "uncertain", "message": "Maybe"})[0] == "uncertain"
    assert classify_executor_outcome("Opening Google Chrome.")[0] == "completed"
    assert classify_executor_outcome("System restarting failed (Access denied).")[0] == "failed"
    assert classify_executor_outcome("Processed your request somehow.")[0] == "uncertain"
    assert classify_executor_outcome("")[0] == "uncertain"
    print("SOFTWARE STRICT OUTCOME CLASSIFICATION PASSED")

    print("\n[SUCCESS] All Third Repair tests PASSED!")


if __name__ == "__main__":
    run_third_repair_tests()
