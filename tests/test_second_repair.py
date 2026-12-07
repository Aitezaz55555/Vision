"""
VISION Second Repair Verification Suite
Tests all unresolved issues from VISION_REPAIR_VERIFICATION_REPORT.md.
Clearly distinguishes:
- Automated software / simulated tests
- Real Windows process, VBS launcher, background mode, and stop_vision.bat tests
"""

import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import vision
import modules.instance_lock as inst_lock
from modules.browser import sanitize_url
from modules.context import ConversationContext
from modules.security import check_permission, validate_safe_url, validate_safe_windows_path
from modules.task_planner import TaskPlanner, classify_executor_outcome


def run_software_and_simulated_tests():
    # ------------------------------------------------------------------
    # 1. PLANNER CONFIRMATION LIFECYCLE & STRUCTURED OUTCOMES (SIMULATED)
    # ------------------------------------------------------------------
    print("=== [SIMULATED] 1. PLANNER CONFIRMATION, DENIAL, FAILURE, TIMEOUT & RESUME ===")
    assert classify_executor_outcome({"ok": True, "status": "completed", "message": "Done"}) == ("completed", "Done")
    assert classify_executor_outcome({"ok": False, "status": "failed", "message": "Auth error"}) == ("failed", "Auth error")
    assert classify_executor_outcome({"ok": False, "status": "uncertain", "message": "Timeout"}) == ("uncertain", "Timeout")

    ctx = ConversationContext()

    # 1a. Confirmation success -> resume completes remaining step
    p1 = TaskPlanner()
    res1 = p1.execute_plan(
        "Send an email to user@example.com subject Hi saying Test, then minimize window",
        ctx,
        lambda i, a, c: {"ok": True, "status": "completed", "message": f"Executed {i}"},
    )
    assert res1["status"] == "awaiting_confirmation"
    assert p1.paused_task is not None and p1.paused_task.pending_step_index == 0
    # Refuses to skip pending step if not resolved yet
    refused = p1.execute_plan(p1.paused_task.goal, ctx, lambda i, a, c: "ok", task_run=p1.paused_task)
    assert refused["status"] == "awaiting_confirmation"

    p1.complete_pending_confirmation(approved=True, ok=True, message="Email sent.", status="completed")
    res1_done = p1.execute_plan(p1.paused_task.goal, ctx, lambda i, a, c: {"ok": True, "message": "Minimized"}, task_run=p1.paused_task)
    assert res1_done["ok"] is True and res1_done["status"] == "completed" and len(res1_done["completed"]) == 2

    # 1b. Confirmation denial -> cancelled
    p2 = TaskPlanner()
    p2.execute_plan(
        "Send an email to user@example.com subject Hi saying Test, then minimize window",
        ctx,
        lambda i, a, c: "Awaiting confirmation",
    )
    den = p2.complete_pending_confirmation(approved=False, ok=False, message="User denied.", status="cancelled")
    assert den["status"] == "cancelled" and p2.paused_task is None

    # 1c. Confirmation execution failure -> resume reports partial/failed, NEVER completed
    p3 = TaskPlanner()
    p3.execute_plan(
        "Send an email to user@example.com subject Hi saying Test, then minimize window",
        ctx,
        lambda i, a, c: "Awaiting confirmation",
    )
    p3.complete_pending_confirmation(approved=True, ok=False, message="Gmail network error", status="failed")
    res3 = p3.execute_plan(p3.paused_task.goal, ctx, lambda i, a, c: {"ok": True, "message": "Minimized"}, task_run=p3.paused_task)
    assert res3["ok"] is False and res3["status"] == "partial" and len(res3["failed"]) == 1

    # 1d. Confirmation timeout -> failed
    p4 = TaskPlanner()
    p4.execute_plan(
        "Send an email to user@example.com subject Hi saying Test, then minimize window",
        ctx,
        lambda i, a, c: "Awaiting confirmation",
    )
    to_res = p4.complete_pending_confirmation(approved=False, ok=False, message="Confirmation timed out.", status="failed")
    assert to_res["status"] == "failed" and p4.paused_task is None
    print("SIMULATED PLANNER CONFIRMATION LIFECYCLE PASSED")

    # ------------------------------------------------------------------
    # 2. DIRECT EXECUTION BOUNDARY & REVALIDATION (SIMULATED)
    # ------------------------------------------------------------------
    print("\n=== [SIMULATED] 2. EXECUTION-BOUNDARY PERMISSION & REVALIDATION ===")
    orig_speak = vision.speak
    try:
        vision.speak = lambda *a, **kw: None
        # Direct execute_intent bypass attempt
        r_unk = vision.execute_intent("evil_exec", {}, "run evil")
        assert "unauthorized" in r_unk.lower()
        r_inj = vision.execute_intent("open_app", {"app": "calc && whoami"}, "open calc && whoami")
        assert "unsafe" in r_inj.lower() or "blocked" in r_inj.lower() or "invalid" in r_inj.lower()

        # Revalidation of pending confirmation when args are invalid
        vision.context.set_confirmation("gmail_send", {"to": "not-an-email", "subject": "x", "body": "y"}, "Confirm?")
        vision.process_command("yes", input_method="text", request_id="test_reval")
        assert not vision.context.has_pending_confirmation()
    finally:
        vision.speak = orig_speak
    print("SIMULATED EXECUTION-BOUNDARY & REVALIDATION PASSED")

    # ------------------------------------------------------------------
    # 3. WINDOWS PATH & URL VALIDATION (SOFTWARE)
    # ------------------------------------------------------------------
    print("\n=== [SOFTWARE] 3. CANONICAL PATH & STRICT URL VALIDATION ===")
    for bad_path in (
        r"\\?\C:\Windows\System32\cmd.exe",
        r"\\.\PhysicalDrive0",
        r"\\server\share\secret",
        r"C:\Users\..\Windows\win.ini",
        r"C:\Program Files\App\bin.exe",
        r"notes.txt:hiddenstream",
    ):
        ok_p, _ = validate_safe_windows_path(bad_path)
        assert ok_p is False, f"Failed to reject path: {bad_path}"

    # Component-aware boundary: C:\Windows2 should NOT be treated as C:\Windows
    ok_w2, _ = validate_safe_windows_path(r"C:\Windows2\myfile.txt")
    assert ok_w2 is True

    # URL validation
    assert validate_safe_url("javascript:alert(1)") is None
    assert validate_safe_url("file:///C:/Windows/win.ini") is None
    assert validate_safe_url("ftp://example.com/file") is None
    assert validate_safe_url("https://user:pass@example.com") is None
    assert validate_safe_url("http://bad host.com") is None
    assert sanitize_url("https://github.com/Aitezaz55555/Vision") == "https://github.com/Aitezaz55555/Vision"
    assert sanitize_url("github.com") == "https://github.com"
    print("SOFTWARE PATH & URL VALIDATION PASSED")

    # ------------------------------------------------------------------
    # 4. MUTEX FAIL-CLOSED ON API EXCEPTION (SIMULATED)
    # ------------------------------------------------------------------
    print("\n=== [SIMULATED] 4. MUTEX FAIL-CLOSED ON API FAILURE ===")
    orig_windll = ctypes.WinDLL
    try:
        def _boom_windll(*a, **kw):
            raise OSError("Simulated Win32 mutex API failure")
        ctypes.WinDLL = _boom_windll
        assert inst_lock.acquire_instance_lock("VisionAI_FailClosed_Test") is False
    finally:
        ctypes.WinDLL = orig_windll
    print("SIMULATED MUTEX FAIL-CLOSED PASSED")


def run_real_windows_tests():
    root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    tmp_dir = tempfile.mkdtemp(prefix="vision_vbs_missing_")
    unrelated_proc = None

    try:
        # ------------------------------------------------------------------
        # 5. REAL WINDOWS: MISSING INTERPRETER IN VBS (NO SYSTEM FALLBACK)
        # ------------------------------------------------------------------
        print("\n=== [REAL WINDOWS] 5. VBS MISSING .VENV REJECTION & LOGGING ===")
        shutil.copyfile(os.path.join(root_dir, "run_vision_silent.vbs"), os.path.join(tmp_dir, "run_vision_silent.vbs"))
        with open(os.path.join(tmp_dir, "vision.py"), "w", encoding="utf-8") as f:
            f.write("print('should never run')\n")

        res_vbs = subprocess.run(
            ["wscript.exe", os.path.join(tmp_dir, "run_vision_silent.vbs")],
            cwd=tmp_dir,
            timeout=10,
        )
        assert res_vbs.returncode == 1, f"Expected exit 1 when .venv missing, got {res_vbs.returncode}"
        log_p = os.path.join(tmp_dir, "data", "logs", "launcher.log")
        assert os.path.isfile(log_p), "launcher.log was not created"
        log_txt = open(log_p, "r", encoding="utf-8").read()
        assert "ERROR: project virtual environment pythonw.exe was not found" in log_txt, log_txt
        print("REAL WINDOWS MISSING .VENV REJECTION PASSED")

        # ------------------------------------------------------------------
        # 6. REAL WINDOWS: BACKGROUND LAUNCH (--background -> NO HUD) + SCOPED STOP
        # ------------------------------------------------------------------
        print("\n=== [REAL WINDOWS] 6. BACKGROUND MODE (NO HUD) & SCOPED STOP ===")
        # Start an unrelated Python process outside Vision project to verify stop_vision.bat leaves it untouched
        unrelated_proc = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(20)"],
            cwd=tmp_dir,
        )

        # Launch Vision via real run_vision_silent.vbs --background
        subprocess.run(
            ["wscript.exe", os.path.join(root_dir, "run_vision_silent.vbs"), "--background"],
            cwd=root_dir,
            timeout=10,
        )
        time.sleep(3.5)

        # Verify launcher.log recorded --background
        real_launcher_log = open(os.path.join(root_dir, "data", "logs", "launcher.log"), "r", encoding="utf-8").read()
        assert "--background" in real_launcher_log.splitlines()[-1], real_launcher_log.splitlines()[-1]

        # Verify NO interface.py process was spawned in background mode
        import psutil
        iface_procs = [
            p for p in psutil.process_iter(["name", "cmdline"])
            if "interface.py" in " ".join(p.info.get("cmdline") or []).lower()
        ]
        assert len(iface_procs) == 0, f"HUD should NOT open in --background mode, found: {iface_procs}"

        # Run stop_vision.bat --nopause
        subprocess.run([os.path.join(root_dir, "stop_vision.bat"), "--nopause"], cwd=root_dir, timeout=15)
        time.sleep(1.0)

        # Verify unrelated process is STILL alive!
        assert unrelated_proc.poll() is None, "stop_vision.bat terminated an unrelated Python process!"

        # Verify Vision pythonw processes are gone
        vis_procs = [
            p for p in psutil.process_iter(["name", "cmdline"])
            if (p.info.get("name") or "").lower().startswith("python")
            and "vision.py" in " ".join(p.info.get("cmdline") or []).lower()
            and os.path.normcase(root_dir) in os.path.normcase(" ".join(p.info.get("cmdline") or []))
        ]
        assert len(vis_procs) == 0, f"Vision processes still running after stop_vision.bat: {vis_procs}"
        print("REAL WINDOWS BACKGROUND MODE & SCOPED STOP PASSED")

    finally:
        if unrelated_proc and unrelated_proc.poll() is None:
            unrelated_proc.terminate()
            unrelated_proc.wait(timeout=3)
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    run_software_and_simulated_tests()
    if "--real-windows" in sys.argv:
        run_real_windows_tests()
    print("\n[SUCCESS] All Second Repair tests PASSED!")
