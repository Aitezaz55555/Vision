"""
VISION Core Desktop Agent Repair — Isolated Automated Test Suite
Tests application routing, MSIX/protocol discovery, action result verification,
ActionResult contract consistency, search bar input/IPC/durable response queue,
and voice/typed routing parity.
All external launches, clipboard, PowerShell, and filesystem paths are mocked/isolated.
"""

import importlib
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from modules.action_result import ActionStatus, make_action_result, normalize_action_result
from modules.context import ConversationContext
from modules.router import match_deterministic_intent
from modules.security import check_permission
from modules.task_planner import classify_executor_outcome
import modules.apps as apps_mod


class TestApplicationAndIntentRouting(unittest.TestCase):
    def setUp(self):
        self.ctx = ConversationContext()

    def test_chatgpt_app_vs_website(self):
        self.assertEqual(match_deterministic_intent("Open ChatGPT", self.ctx), ("open_app", {"app": "chatgpt"}))
        self.assertEqual(match_deterministic_intent("Launch ChatGPT desktop app", self.ctx), ("open_app", {"app": "chatgpt"}))
        self.assertEqual(match_deterministic_intent("Open ChatGPT website", self.ctx), ("open_site", {"site": "chatgpt"}))
        self.assertEqual(match_deterministic_intent("Open ChatGPT in browser", self.ctx), ("open_site", {"site": "chatgpt"}))
        self.assertEqual(match_deterministic_intent("Open chatgpt.com", self.ctx), ("open_site", {"site": "chatgpt"}))

    def test_vscode_vs_code_files(self):
        self.assertEqual(match_deterministic_intent("Open VS Code", self.ctx), ("open_app", {"app": "vscode"}))
        self.assertEqual(match_deterministic_intent("Open Visual Studio Code", self.ctx), ("open_app", {"app": "vscode"}))

        intent_files, args_files = match_deterministic_intent("Find code files", self.ctx)
        self.assertEqual(intent_files, "find_files")
        self.assertIn("code", args_files["query"].lower())

        intent_vsc_files, _ = match_deterministic_intent("Find VS Code files", self.ctx)
        self.assertEqual(intent_vsc_files, "find_files")

        intent_py_code, _ = match_deterministic_intent("Find my python code", self.ctx)
        self.assertEqual(intent_py_code, "find_files")

    def test_gmail_site_vs_api(self):
        self.assertEqual(match_deterministic_intent("Open Gmail", self.ctx), ("open_site", {"site": "gmail"}))
        self.assertEqual(match_deterministic_intent("Check my unread emails", self.ctx), ("email_unread", {"provider": "gmail"}))
        intent_list, args_list = match_deterministic_intent("Search my gmail emails from Alice", self.ctx)
        self.assertEqual(intent_list, "email_list")
        self.assertEqual(args_list["provider"], "gmail")

    def test_web_search_and_other_apps(self):
        self.assertEqual(match_deterministic_intent("Open Chrome", self.ctx), ("open_app", {"app": "chrome"}))
        self.assertEqual(match_deterministic_intent("Open WhatsApp", self.ctx), ("open_app", {"app": "whatsapp"}))
        self.assertEqual(match_deterministic_intent("Open WhatsApp web", self.ctx), ("open_site", {"site": "whatsapp"}))
        self.assertEqual(match_deterministic_intent("Open Notepad", self.ctx), ("open_app", {"app": "notepad"}))
        self.assertEqual(match_deterministic_intent("Open Calculator", self.ctx), ("open_app", {"app": "calculator"}))

        s_intent, s_args = match_deterministic_intent("Search the web for latest AI news", self.ctx)
        self.assertEqual(s_intent, "search")
        self.assertIn("latest AI news", s_args["query"])

    def test_ambiguous_and_unknown_commands_are_safe(self):
        self.assertEqual(match_deterministic_intent("open", self.ctx), ("clarify_action", {"action": "open"}))
        self.assertEqual(match_deterministic_intent("close", self.ctx), ("clarify_action", {"action": "close"}))
        self.assertEqual(match_deterministic_intent("blargle flargle xyz", self.ctx), ("chat", {}))

    def test_typed_and_voice_routing_parity_and_security(self):
        pairs = [
            ("Open ChatGPT", "Hey Vision, can you please open ChatGPT?"),
            ("Open VS Code", "Vision, open VS Code please"),
            ("Search for Python asyncio", "Could you search for Python asyncio"),
        ]
        for typed, voice in pairs:
            i1, a1 = match_deterministic_intent(typed, self.ctx)
            i2, a2 = match_deterministic_intent(voice, self.ctx)
            self.assertEqual((i1, a1), (i2, a2))
            allowed, _, _ = check_permission(i1, a1, raw_text=typed)
            self.assertTrue(allowed)


class TestApplicationExecutionAndVerification(unittest.TestCase):
    def test_installed_app_verified_new_process_completed(self):
        mock_proc = MagicMock()
        mock_proc.pid = 4242
        mock_proc.poll.return_value = None

        baseline = {"pids": {}, "hwnds": {}}
        after = {"pids": {4242: "notepad.exe"}, "hwnds": {}}

        with patch.object(apps_mod, "find_application_path", return_value=r"C:\Fake\notepad.exe"), \
             patch("modules.apps.subprocess.Popen", return_value=mock_proc), \
             patch.object(apps_mod, "_snapshot_target_presence", side_effect=[baseline, after]):
            res = apps_mod.launch_application_verified("notepad", verify_timeout=0.3)
            self.assertEqual(res.status, ActionStatus.COMPLETED)
            self.assertTrue(res.ok)
            self.assertEqual(res.evidence.get("pid"), 4242)
            self.assertEqual(res.evidence.get("verified_by"), "new_process")

    def test_popen_alive_without_target_evidence_is_uncertain_not_completed(self):
        mock_proc = MagicMock()
        mock_proc.pid = 7777
        mock_proc.poll.return_value = None  # Still alive, but no target process/window!

        empty_snap = {"pids": {}, "hwnds": {}}
        with patch.object(apps_mod, "find_application_path", return_value=r"C:\Fake\wrapper.exe"), \
             patch("modules.apps.subprocess.Popen", return_value=mock_proc), \
             patch.object(apps_mod, "_snapshot_target_presence", return_value=empty_snap):
            res = apps_mod.launch_application_verified("notepad", verify_timeout=0.25)
            self.assertEqual(res.status, ActionStatus.UNCERTAIN)
            self.assertFalse(res.ok)
            self.assertEqual(res.evidence.get("verified_by"), "none")

    def test_preexisting_window_or_process_does_not_falsely_verify_new_launch(self):
        mock_proc = MagicMock()
        mock_proc.pid = 8888
        mock_proc.poll.return_value = 0

        existing_snap = {
            "pids": {1111: "chrome.exe"},
            "hwnds": {9001: {"hwnd": 9001, "pid": 1111, "title": "Google Chrome", "process": "chrome.exe"}},
        }
        with patch.object(apps_mod, "find_application_path", return_value=r"C:\Fake\chrome.exe"), \
             patch("modules.apps.subprocess.Popen", return_value=mock_proc), \
             patch.object(apps_mod, "_snapshot_target_presence", return_value=existing_snap):
            res = apps_mod.launch_application_verified("chrome", verify_timeout=0.25)
            self.assertEqual(res.status, ActionStatus.UNCERTAIN)
            self.assertFalse(res.ok)
            self.assertEqual(res.evidence.get("verified_by"), "preexisting_only")
            self.assertIn("already running", res.message.lower())

    def test_scan_start_apps_json_and_explorer_appsfolder_dispatch(self):
        sample_json = json.dumps([
            {"Name": "ChatGPT", "AppID": "OpenAI.Codex_2p2nqsd0c76g0!App"},
            {"Name": "ChatGPT Classic", "AppID": "OpenAI.ChatGPT-Desktop_2p2nqsd0c76g0!ChatGPT"},
        ])
        mock_run = MagicMock(returncode=0, stdout=sample_json)
        with patch("modules.apps.sys.platform", "win32"), \
             patch("modules.apps.subprocess.run", return_value=mock_run):
            parsed = apps_mod.scan_start_apps()
            self.assertIn("chatgpt classic", parsed)
            self.assertEqual(parsed["chatgpt"], r"shell:AppsFolder\OpenAI.Codex_2p2nqsd0c76g0!App")

        # Singleton dict JSON & malformed JSON handling
        mock_single = MagicMock(returncode=0, stdout=json.dumps({"Name": "WhatsApp Beta", "AppID": "5319275A.App!App"}))
        with patch("modules.apps.sys.platform", "win32"), \
             patch("modules.apps.subprocess.run", return_value=mock_single):
            self.assertEqual(apps_mod.scan_start_apps()["whatsapp beta"], r"shell:AppsFolder\5319275A.App!App")

        mock_bad = MagicMock(returncode=0, stdout="{bad json")
        with patch("modules.apps.sys.platform", "win32"), \
             patch("modules.apps.subprocess.run", return_value=mock_bad):
            self.assertEqual(apps_mod.scan_start_apps(), {})

        # Explorer shell:AppsFolder dispatch
        mock_proc = MagicMock(pid=999)
        mock_proc.poll.return_value = 0
        target = r"shell:AppsFolder\OpenAI.ChatGPT-Desktop_2p2nqsd0c76g0!ChatGPT"
        with patch.object(apps_mod, "find_application_path", return_value=target), \
             patch("modules.apps.subprocess.Popen", return_value=mock_proc) as popen_mock, \
             patch.object(apps_mod, "_snapshot_target_presence", return_value={"pids": {}, "hwnds": {}}):
            res = apps_mod.launch_application_verified("chatgpt", verify_timeout=0.25)
            popen_mock.assert_called_once_with(["explorer.exe", target], shell=False)
            self.assertEqual(res.status, ActionStatus.UNCERTAIN)
            self.assertEqual(res.evidence.get("method"), "apps_folder")

    def test_missing_app_fails_honestly(self):
        with patch.object(apps_mod, "find_application_path", return_value=None):
            res = apps_mod.launch_application_verified("nonexistent_app_xyz", verify_timeout=0.2)
            self.assertEqual(res.status, ActionStatus.FAILED)
            self.assertFalse(res.ok)
            self.assertIn("could not find", res.message.lower())

    def test_invalid_empty_target_fails(self):
        res = apps_mod.launch_application_verified("   ", verify_timeout=0.2)
        self.assertEqual(res.status, ActionStatus.FAILED)
        self.assertFalse(res.ok)

        allowed, _, _ = check_permission("open_app", {"app": "chrome && calc"}, raw_text="open chrome && calc")
        self.assertFalse(allowed)

    def test_failed_launch_nonzero_exit_or_exception(self):
        mock_proc = MagicMock()
        mock_proc.poll.return_value = 1

        with patch.object(apps_mod, "find_application_path", return_value=r"C:\Fake\app.exe"), \
             patch("modules.apps.subprocess.Popen", return_value=mock_proc), \
             patch.object(apps_mod, "_snapshot_target_presence", return_value={"pids": {}, "hwnds": {}}):
            res = apps_mod.launch_application_verified("notepad", verify_timeout=0.3)
            self.assertEqual(res.status, ActionStatus.FAILED)
            self.assertFalse(res.ok)

        with patch.object(apps_mod, "find_application_path", return_value=r"C:\Fake\app.exe"), \
             patch("modules.apps.subprocess.Popen", side_effect=OSError("Access denied")), \
             patch.object(apps_mod, "_snapshot_target_presence", return_value={"pids": {}, "hwnds": {}}):
            res2 = apps_mod.launch_application_verified("notepad", verify_timeout=0.2)
            self.assertEqual(res2.status, ActionStatus.FAILED)
            self.assertFalse(res2.ok)

    def test_vscode_prefers_code_exe_over_cmd(self):
        with patch("modules.apps.os.path.isabs", return_value=True), \
             patch("modules.apps.os.path.isfile", side_effect=lambda p: p.endswith("Code.exe")):
            path = apps_mod.find_application_path("vscode")
            self.assertIsNotNone(path)
            self.assertTrue(path.endswith("Code.exe"))


class TestActionResultContractAndConsistency(unittest.TestCase):
    def test_normalize_action_result_never_marks_failure_string_completed(self):
        for bad_msg in (
            "Failed to launch Notepad.",
            "Sorry Sir, I could not open WhatsApp.",
            "Unauthorized action blocked.",
            "Permission denied.",
        ):
            r = normalize_action_result("open_app", bad_msg)
            self.assertEqual(r.status, ActionStatus.FAILED)
            self.assertFalse(r.ok)
            st, _ = classify_executor_outcome(r.to_dict())
            self.assertEqual(st, "failed")

    def test_normalize_action_result_handles_started_and_ambiguous_strings(self):
        r_started = make_action_result("whatsapp_message", ActionStatus.STARTED, "Please confirm send?")
        self.assertEqual(r_started.status, ActionStatus.STARTED)
        self.assertFalse(r_started.ok)

        r_ambig = normalize_action_result("chat", "Something happened maybe")
        self.assertEqual(r_ambig.status, ActionStatus.UNCERTAIN)
        self.assertFalse(r_ambig.ok)

    def test_process_command_classifies_legacy_failure_string_as_error(self):
        import vision as v
        captured = []

        def fake_state(state, text="", result="", **kwargs):
            captured.append((state, result, kwargs.get("request_id"), kwargs.get("hud_status")))

        with patch.object(v, "set_vision_state", side_effect=fake_state), \
             patch.object(v, "execute_intent", return_value="Failed to open Notepad."), \
             patch.object(v, "save_conversation"), \
             patch.object(v, "db_append_turn"):
            v.process_command("open notepad", input_method="text", request_id="req_fail_str")

        final = [c for c in captured if c[2] == "req_fail_str" and c[1]]
        self.assertTrue(final)
        self.assertEqual(final[-1][0], "error")
        self.assertEqual(final[-1][3], "ACTION FAILED")

    def test_whatsapp_confirmation_arms_started_status(self):
        import vision as v
        orig_speak = v.speak
        orig_ctx = v.context
        try:
            v.speak = lambda *a, **kw: None
            v.context = ConversationContext()
            res = v.execute_intent_result("whatsapp_message", {"contact": "Ali", "message": "Hi"}, "send whatsapp")
            self.assertEqual(res.status, ActionStatus.STARTED)
            self.assertTrue(v.context.has_pending_confirmation())
        finally:
            v.speak = orig_speak
            v.context = orig_ctx


class TestSearchBarAndHUDDelivery(unittest.TestCase):
    def setUp(self):
        import interface as iface
        self.iface = iface
        self.tmp_dir = tempfile.mkdtemp(prefix="vision_sb_test_")
        self.orig_req_dir = iface.DATA_REQUESTS_DIR
        self.orig_resp_dir = iface.DATA_RESPONSES_DIR
        self.orig_uq = iface.DATA_USER_QUERY
        iface.DATA_REQUESTS_DIR = os.path.join(self.tmp_dir, "requests")
        iface.DATA_RESPONSES_DIR = os.path.join(self.tmp_dir, "responses")
        iface.DATA_USER_QUERY = os.path.join(self.tmp_dir, "user_query.json")
        iface._INPUT_STATE["text"] = ""
        iface._INPUT_STATE["cursor_pos"] = 0
        iface._INPUT_STATE["chat_history"] = []
        iface._INPUT_STATE["seen_response_ids"] = []
        iface._INPUT_STATE["last_recorded_req_id"] = ""
        iface._INPUT_STATE["last_recorded_reply"] = ""
        iface._clear_selection()

    def tearDown(self):
        self.iface.DATA_REQUESTS_DIR = self.orig_req_dir
        self.iface.DATA_RESPONSES_DIR = self.orig_resp_dir
        self.iface.DATA_USER_QUERY = self.orig_uq

    def test_fresh_module_initial_focus_is_active(self):
        # Reload interface in isolation without mutating active beforehand
        fresh = importlib.reload(self.iface)
        self.assertTrue(fresh._INPUT_STATE["active"])
        # Re-apply temp dirs for subsequent tests
        fresh.DATA_REQUESTS_DIR = os.path.join(self.tmp_dir, "requests")
        fresh.DATA_RESPONSES_DIR = os.path.join(self.tmp_dir, "responses")
        fresh.DATA_USER_QUERY = os.path.join(self.tmp_dir, "user_query.json")

    def test_enter_and_numpad_enter_and_rapid_submissions(self):
        for ch in "Open Chrome":
            self.iface._handle_input_key(ord(ch))
        self.iface._handle_input_key(13, is_shift=False)
        self.assertEqual(self.iface._INPUT_STATE["text"], "")

        for ch in "Open Calc":
            self.iface._handle_input_key(ord(ch))
        self.iface._handle_input_key(10, is_shift=False)  # Numpad Enter / LF
        self.assertEqual(self.iface._INPUT_STATE["text"], "")

        self.iface.submit_text_input("Check battery")

        files = sorted(os.listdir(self.iface.DATA_REQUESTS_DIR))
        self.assertEqual(len(files), 3)
        texts = []
        for f in files:
            with open(os.path.join(self.iface.DATA_REQUESTS_DIR, f), "r", encoding="utf-8") as fp:
                texts.append(json.load(fp)["text"])
        self.assertEqual(texts, ["Open Chrome", "Open Calc", "Check battery"])

    def test_unicode_paste_and_safe_render(self):
        with patch.object(self.iface, "_clipboard_get", return_value="Hello 世界 🚀"):
            ok = self.iface._paste_into_input()
        self.assertTrue(ok)
        self.assertEqual(self.iface._INPUT_STATE["text"], "Hello 世界 🚀")
        safe = self.iface._hud_safe_text(self.iface._INPUT_STATE["text"])
        self.assertTrue(all(32 <= ord(c) <= 126 for c in safe))

    def test_multiline_input_shift_enter(self):
        for ch in "Line1":
            self.iface._handle_input_key(ord(ch))
        self.iface._handle_input_key(13, is_shift=True)
        for ch in "Line2":
            self.iface._handle_input_key(ord(ch))
        self.assertEqual(self.iface._INPUT_STATE["text"], "Line1\nLine2")
        self.iface._handle_input_key(13, is_shift=False)
        files = os.listdir(self.iface.DATA_REQUESTS_DIR)
        self.assertEqual(len(files), 1)
        with open(os.path.join(self.iface.DATA_REQUESTS_DIR, files[0]), "r", encoding="utf-8") as fp:
            self.assertEqual(json.load(fp)["text"], "Line1\nLine2")

    def test_multiple_rapid_responses_are_all_delivered_in_order(self):
        import vision as v
        resp_dir = self.iface.DATA_RESPONSES_DIR
        os.makedirs(resp_dir, exist_ok=True)

        v.emit_hud_response("req_1", "cmd 1", "Reply 1", state="response_ready", responses_dir=resp_dir)
        v.emit_hud_response("req_2", "cmd 2", "Reply 2", state="error", responses_dir=resp_dir)
        v.emit_hud_response("req_3", "cmd 3", "Reply 3", state="interrupted", responses_dir=resp_dir)

        added = self.iface.poll_hud_responses(responses_dir=resp_dir, now=100.0)
        self.assertEqual(added, 3)
        self.assertEqual(
            [(r, t) for r, t, _ in self.iface._INPUT_STATE["chat_history"]],
            [("VISION", "Reply 1"), ("ERROR", "Reply 2"), ("VISION", "Reply 3")],
        )
        self.assertEqual(os.listdir(resp_dir), [])

    def test_interrupted_tts_still_delivers_hud_response(self):
        import vision as v
        captured_states = []

        def fake_set_state(state, text="", result="", **kwargs):
            captured_states.append((state, result, kwargs.get("request_id"), kwargs.get("hud_status")))

        v.tts_manager.cancel_event.set()
        try:
            with patch.object(v, "set_vision_state", side_effect=fake_state) if False else patch.object(v, "set_vision_state", side_effect=fake_set_state), \
                 patch.object(v, "execute_intent", return_value={"action": "open_app", "status": "completed", "action_status": "COMPLETED", "message": "Opened Notepad."}), \
                 patch.object(v, "save_conversation"), \
                 patch.object(v, "db_append_turn"):
                v.process_command("open notepad", input_method="text", request_id="req_test_1")
        finally:
            v.tts_manager.cancel_event.clear()

        final = [s for s in captured_states if s[2] == "req_test_1" and s[1]]
        self.assertTrue(len(final) >= 1)
        self.assertEqual(final[-1][0], "interrupted")
        self.assertEqual(final[-1][1], "Opened Notepad.")


if __name__ == "__main__":
    unittest.main(verbosity=2)
