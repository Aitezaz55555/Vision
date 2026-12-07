"""
VISION Phase 2 Continuation Verification Suite: Windows Automation & Application Control
Clearly distinguishes REAL WINDOWS EXECUTION tests from SIMULATED/SAFETY tests.
"""

import os
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import modules.files as files_mod
from modules.apps import (
    launch_application,
    close_application,
    is_application_running,
    switch_to_application,
    control_window,
)
from modules.app_automation import list_open_windows
from modules.context import ConversationContext
from modules.router import match_deterministic_intent
from modules.system import get_volume_level, control_volume, get_system_summary, get_ram_info


def run_windows_automation_tests():
    tmp_dir = tempfile.mkdtemp(prefix="vision_win_auto_")
    try:
        # ------------------------------------------------------------------
        # A. REAL WINDOWS DESKTOP EXECUTION
        # ------------------------------------------------------------------
        print("=== [REAL WINDOWS] 1. APPLICATION LAUNCH, DETECT, SWITCH & CLOSE ===")
        ok_launch, msg_launch, key = launch_application("notepad")
        assert ok_launch and key == "notepad", msg_launch
        time.sleep(0.8)

        running, _ = is_application_running("notepad")
        assert running is True, "Notepad should be detected as running after launch"

        # Switch to Notepad window (may fail only if headless/no desktop session, so check cleanly)
        sw_ok, sw_msg = switch_to_application("notepad")
        print(f"Switch result: ok={sw_ok} msg={sw_msg}")

        ok_close, msg_close = close_application("notepad")
        assert ok_close, msg_close
        time.sleep(0.5)
        running_after, _ = is_application_running("notepad")
        assert running_after is False, "Notepad should no longer be running after close"
        print("REAL WINDOWS APP LIFECYCLE PASSED")

        print("\n=== [REAL WINDOWS] 2. WINDOW ENUMERATION & SYSTEM STATUS ===")
        wins = list_open_windows()
        assert isinstance(wins, list)
        ram_msg = get_ram_info()
        assert isinstance(ram_msg, str) and "RAM" in ram_msg
        sum_msg = get_system_summary()
        assert isinstance(sum_msg, str) and len(sum_msg) > 10
        print(f"REAL WINDOWS SYSTEM INFO PASSED (open_windows={len(wins)})")

        print("\n=== [REAL WINDOWS] 3. VOLUME CONTROL (NON-DESTRUCTIVE) ===")
        orig_vol = get_volume_level()
        if orig_vol is not None:
            v_ok, _ = control_volume("set", orig_vol)
            assert v_ok
            print(f"REAL WINDOWS VOLUME PASSED (level={orig_vol}%)")
        else:
            print("VOLUME ENDPOINT UNAVAILABLE IN SANDBOX/SESSION (skipped safely)")

        print("\n=== [REAL WINDOWS] 4. SAFE FOLDER CREATION & FILE SAFETY ===")
        orig_std = dict(files_mod.STANDARD_FOLDERS)
        try:
            files_mod.STANDARD_FOLDERS["desktop"] = tmp_dir
            f_ok, f_msg, f_path = files_mod.create_safe_folder("StudyNotes", location="desktop")
            assert f_ok and f_path and os.path.isdir(f_path), f_msg
            # Duplicate folder creation handled gracefully
            f_ok2, f_msg2, _ = files_mod.create_safe_folder("StudyNotes", location="desktop")
            assert f_ok2 and "already exists" in f_msg2.lower()
        finally:
            files_mod.STANDARD_FOLDERS.update(orig_std)
        print("REAL FOLDER CREATION PASSED")

        # ------------------------------------------------------------------
        # B. SIMULATED / SAFETY / ROUTING TESTS
        # ------------------------------------------------------------------
        print("\n=== [SIMULATED] 5. UNKNOWN APP, INVALID PATH & AMBIGUITY ===")
        ok_bad, msg_bad, _ = launch_application("nonexistent_app_xyz_999")
        assert not ok_bad and "could not find" in msg_bad.lower()

        assert files_mod.is_path_safe(r"C:\Windows\System32\cmd.exe") is False
        bad_f_ok, _, _ = files_mod.create_safe_folder("../escape_attempt")
        assert not bad_f_ok

        ctx = ConversationContext()
        assert match_deterministic_intent("open", ctx)[0] == "clarify_action"
        assert match_deterministic_intent("close", ctx)[0] == "clarify_action"
        assert match_deterministic_intent("switch to", ctx)[0] == "clarify_action"

        assert match_deterministic_intent("open my Vision project in VS Code", ctx) == ("open_project_vscode", {"project": "vision"})
        assert match_deterministic_intent("switch to chrome", ctx) == ("switch_app", {"app": "chrome"})
        assert match_deterministic_intent("is chrome running", ctx) == ("check_app_running", {"app": "chrome"})
        assert match_deterministic_intent("create a folder named StudyNotes in documents", ctx) == (
            "create_folder",
            {"name": "studynotes", "location": "documents"},
        )
        assert match_deterministic_intent("minimize window", ctx) == ("window_minimize", {})
        assert match_deterministic_intent("shut down my pc", ctx) == ("shutdown_request", {})
        print("SIMULATED SAFETY & ROUTING PASSED")

        print("\n[SUCCESS] All Phase 2 Windows Automation tests PASSED!")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    run_windows_automation_tests()
