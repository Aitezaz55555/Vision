"""
Focused Regression Suite for Codex Independent Audit Critical & High Repairs
Clearly distinguishes:
- Automated software tests
- Simulated tests
- Real Windows process/mutex tests
"""

import os
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from modules.context import ConversationContext
from modules.security import check_permission, log_audit_event, redact_sensitive
from modules.task_planner import TaskPlanner, classify_executor_outcome


def run_critical_repair_tests():
    # ------------------------------------------------------------------
    # 1. AUTOMATED SOFTWARE / SIMULATED: PLANNER SAFETY
    # ------------------------------------------------------------------
    print("=== [SIMULATED] 1. PLANNER OUTCOME VALIDATION & NO UNSAFE RETRIES ===")
    assert classify_executor_outcome("ERROR: action failed")[0] == "failed"
    assert classify_executor_outcome("Sorry Sir, I could not find Foobar.")[0] == "failed"
    assert classify_executor_outcome("Permission denied while creating folder.")[0] == "failed"
    assert classify_executor_outcome({"ok": False, "message": "Auth failed"})[0] == "failed"
    assert classify_executor_outcome("")[0] == "uncertain"
    assert classify_executor_outcome("Which application would you like me to open?")[0] == "uncertain"
    assert classify_executor_outcome({"ok": True, "message": "Done"})[0] == "completed"

    ctx = ConversationContext()
    planner = TaskPlanner()

    # False success prevention: executor returns error string without raising
    res_false = planner.execute_plan(
        "Open Chrome and minimize window",
        ctx,
        lambda intent, args, c: "ERROR: failed to launch Chrome" if intent == "open_app" else "Window minimized.",
    )
    assert res_false["ok"] is False and res_false["status"] == "partial", res_false
    assert len(res_false["failed"]) == 1 and len(res_false["completed"]) == 1

    # Non-idempotent action MUST NOT be retried on exception
    side_effect_calls = {"n": 0}
    def _non_idemp_boom(intent, args, c):
        if intent == "create_folder":
            side_effect_calls["n"] += 1
            raise RuntimeError("Disk IO error after mkdir")
        return "OK"

    res_no_retry = planner.execute_plan("Create folder StudyNotes and minimize window", ctx, _non_idemp_boom)
    assert side_effect_calls["n"] == 1, f"Non-idempotent action retried {side_effect_calls['n']} times!"
    assert res_no_retry["ok"] is False and len(res_no_retry["uncertain"]) == 1

    # Idempotent read-only action MAY retry once
    read_calls = {"n": 0}
    def _idemp_flaky(intent, args, c):
        if intent == "battery":
            read_calls["n"] += 1
            if read_calls["n"] == 1:
                raise RuntimeError("Transient WMI hiccup")
            return "Battery at 85%."
        return "RAM at 40%."

    res_retry = planner.execute_plan("Check battery status and check RAM usage", ctx, _idemp_flaky)
    assert read_calls["n"] == 2 and res_retry["ok"] is True

    # Cancellation mid-plan stops subsequent steps
    steps_seen = []
    def _cancel_mid(intent, args, c):
        steps_seen.append(intent)
        planner.cancel_active()
        return "Step 1 done"

    res_can = planner.execute_plan("Open Chrome and minimize window", ctx, _cancel_mid)
    assert res_can["status"] == "cancelled" and steps_seen == ["open_app"]
    print("SIMULATED PLANNER SAFETY PASSED")

    # ------------------------------------------------------------------
    # 2. AUTOMATED SOFTWARE: CAPABILITY-BASED SECURITY & ARG VALIDATION
    # ------------------------------------------------------------------
    print("\n=== [SOFTWARE] 2. DENY-BY-DEFAULT SECURITY & ARGUMENT VALIDATION ===")
    # Unknown / unauthorized intents blocked
    assert check_permission("unknown_tool", {}, "do something")[0] is False
    assert check_permission("", {}, "hello")[0] is False
    assert check_permission("exec_shell", {"cmd": "whoami"}, "exec_shell")[0] is False

    # Alternate dangerous shell wording blocked
    for bad_cmd in (
        "cmd.exe /c calc",
        "pwsh -c Get-Process",
        "certutil -decode a b",
        "open chrome && calc",
        "echo `whoami`",
        "echo $(id)",
    ):
        assert check_permission("chat", {}, bad_cmd)[0] is False, f"Failed to block: {bad_cmd}"

    # Malformed arguments blocked
    assert check_permission("open_app", {"app": "chrome; calc"}, "open chrome")[0] is False
    assert check_permission("open_site", {"site": "javascript:alert(1)"}, "open site")[0] is False
    assert check_permission("create_folder", {"name": "../escape"}, "create folder")[0] is False
    assert check_permission("open_folder", {"folder": r"C:\Windows\System32"}, "open folder")[0] is False
    assert check_permission("volume_set", {"value": 150}, "set volume 150")[0] is False
    assert check_permission("email_send_request", {"to": "bad-address"}, "send email")[0] is False
    assert check_permission("open_app", "not_a_dict", "open chrome")[0] is False

    # Valid confirmation-required actions
    ok_em, _, req_em = check_permission("email_send_request", {"to": "user@example.com"}, "send email")
    assert ok_em is True and req_em is True
    ok_sh, _, req_sh = check_permission("shutdown_request", {}, "shut down pc")
    assert ok_sh is True and req_sh is True

    # JWT & bearer redaction
    assert "[REDACTED_KEY]" in redact_sensitive("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.signature12345")
    assert "[REDACTED]" in redact_sensitive("authorization=BearerXYZ")
    print("SOFTWARE SECURITY & ARG VALIDATION PASSED")

    # ------------------------------------------------------------------
    # 3. REAL WINDOWS: CROSS-PROCESS MUTEX & SCOPED DEPLOYMENT CHECKS
    # ------------------------------------------------------------------
    print("\n=== [REAL WINDOWS] 3. CROSS-PROCESS MUTEX & LAUNCHER SCOPING ===")
    mutex = "VisionAI_CriticalRepair_Test_Mutex_8822"
    holder = subprocess.Popen(
        [
            sys.executable,
            "-c",
            f"import time; from modules.instance_lock import acquire_instance_lock, release_instance_lock; "
            f"ok = acquire_instance_lock({mutex!r}); print('HELD:' + str(ok), flush=True); time.sleep(3); release_instance_lock()",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        line = holder.stdout.readline().strip()
        assert line == "HELD:True", f"Child failed to hold mutex: {line}"
        from modules.instance_lock import acquire_instance_lock, release_instance_lock
        assert acquire_instance_lock(mutex) is False, "Second process must NOT acquire held mutex!"
    finally:
        holder.terminate()
        holder.wait(timeout=3)

    # Verify stop_vision.bat scopes to project root
    root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    stop_bat = open(os.path.join(root_dir, "stop_vision.bat"), "r", encoding="utf-8").read()
    assert "os.path.normcase(os.path.abspath('.'))" in stop_bat and "root in os.path.normcase(cmd)" in stop_bat

    # Verify run_vision_silent.vbs logs errors
    vbs_txt = open(os.path.join(root_dir, "run_vision_silent.vbs"), "r", encoding="utf-8").read()
    assert "WriteLog" in vbs_txt and "Err.Number" in vbs_txt
    print("REAL WINDOWS MUTEX & LAUNCHER SCOPING PASSED")

    print("\n[SUCCESS] All Critical Repair tests PASSED!")


if __name__ == "__main__":
    run_critical_repair_tests()
