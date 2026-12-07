"""
VISION Phase 3 Verification Suite: Internet, YouTube, Gmail & Outlook Integrations
Clearly distinguishes MOCKED/ISOLATED tests from ACTUAL ONLINE tests.
"""

import json
import os
import sys
import webbrowser

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import modules.youtube as yt_mod
from modules.browser import sanitize_url
from modules.context import ConversationContext
from modules.credentials import delete_secret, get_secret, store_secret
from modules.email_gmail import GmailClient
from modules.email_outlook import OutlookClient
from modules.router import match_deterministic_intent


def run_mocked_phase3_tests():
    # 1. Windows Credential Manager (keyring)
    print("=== [REAL WINDOWS VAULT] 1. KEYRING CREDENTIAL STORAGE ===")
    test_k = "vision_phase3_test_secret"
    assert store_secret(test_k, "tok_abc_123") is True
    assert get_secret(test_k) == "tok_abc_123"
    assert delete_secret(test_k) is True
    assert get_secret(test_k) is None
    print("REAL WINDOWS KEYRING VAULT PASSED")

    # 2. Browser URL Sanitization
    print("\n=== [MOCKED] 2. URL SANITIZATION ===")
    assert sanitize_url("javascript:alert(1)") is None
    assert sanitize_url("file:///C:/Windows/win.ini") is None
    assert sanitize_url("https://github.com/Aitezaz55555/Vision") == "https://github.com/Aitezaz55555/Vision"
    print("MOCKED URL SANITIZATION PASSED")

    # 3. YouTube Channel vs Video Distinction & Network Error
    print("\n=== [MOCKED] 3. YOUTUBE CHANNEL VS VIDEO ===")
    orig_search = yt_mod.search_youtube
    orig_open = webbrowser.open
    opened_urls = []
    try:
        webbrowser.open = lambda u: opened_urls.append(u) or True
        yt_mod.search_youtube = lambda q, target_type="auto", timeout=8.0: {
            "ok": True,
            "status": "ok",
            "channels": [{"type": "channel", "title": "Munnabhai Gaming", "url": "https://www.youtube.com/@MunnabhaiGaming"}],
            "videos": [{"type": "video", "title": "Python Tutorial", "url": "https://www.youtube.com/watch?v=abc123"}],
        }
        ok_ch, msg_ch, info_ch = yt_mod.open_youtube_target("Munnabhai Gaming", prefer_channel=True)
        assert ok_ch and info_ch["type"] == "channel" and "@MunnabhaiGaming" in opened_urls[-1], msg_ch

        ok_vid, msg_vid, info_vid = yt_mod.open_youtube_target("Python tutorial", prefer_channel=False)
        assert ok_vid and info_vid["type"] == "video" and "watch?v=abc123" in opened_urls[-1], msg_vid

        # Network error
        yt_mod.search_youtube = lambda q, target_type="auto", timeout=8.0: {
            "ok": False, "status": "network_error", "channels": [], "videos": [], "error": "DNS failed"
        }
        ok_net, msg_net, _ = yt_mod.open_youtube_target("Munnabhai Gaming")
        assert not ok_net and "could not reach youtube" in msg_net.lower()
    finally:
        yt_mod.search_youtube = orig_search
        webbrowser.open = orig_open
    print("MOCKED YOUTUBE PASSED")

    # 4. Gmail Mocked API + Auth/Empty/Network States
    print("\n=== [MOCKED] 4. GMAIL INTEGRATION ===")
    gm_unauth = GmailClient(creds_loader=lambda interactive=False: (None, "auth_required", "Sign-in needed"))
    res_unauth = gm_unauth.get_unread_count()
    assert not res_unauth["ok"] and res_unauth["status"] == "auth_required"

    class _FakeExec:
        def __init__(self, data):
            self._d = data

        def execute(self):
            return self._d

    class _FakeMessages:
        def __init__(self, unread=0):
            self._unread = unread

        def list(self, **kw):
            return _FakeExec({"resultSizeEstimate": self._unread, "messages": [] if self._unread == 0 else [{"id": "m1"}]})

        def get(self, **kw):
            return _FakeExec({"snippet": "Hello Sir", "payload": {"headers": [{"name": "From", "value": "boss@example.com"}, {"name": "Subject", "value": "Project Update"}]}})

        def send(self, **kw):
            return _FakeExec({"id": "sent_1"})

    class _FakeDrafts:
        def create(self, **kw):
            return _FakeExec({"id": "draft_1"})

    class _FakeUsers:
        def __init__(self, unread=0):
            self._unread = unread

        def messages(self):
            return _FakeMessages(self._unread)

        def drafts(self):
            return _FakeDrafts()

    class _FakeGmailSvc:
        def __init__(self, unread=0):
            self._unread = unread

        def users(self):
            return _FakeUsers(self._unread)

    # Empty inbox (0 unread) vs populated inbox (3 unread)
    gm_empty = GmailClient(creds_loader=lambda interactive=False: (object(), "ok", ""), service_builder=lambda c: _FakeGmailSvc(0))
    r_empty = gm_empty.get_unread_count()
    assert r_empty["ok"] and r_empty["unread_count"] == 0

    gm_ok = GmailClient(creds_loader=lambda interactive=False: (object(), "ok", ""), service_builder=lambda c: _FakeGmailSvc(3))
    assert gm_ok.get_unread_count()["unread_count"] == 3
    assert gm_ok.list_recent_emails()["emails"][0]["subject"] == "Project Update"
    assert gm_ok.create_draft("a@b.com", "Hi", "Body")["draft_id"] == "draft_1"
    prep = gm_ok.prepare_send_email("a@b.com", "Hi", "Body")
    assert prep["needs_confirmation"] is True and prep["action"] == "gmail_send"
    assert gm_ok.execute_send_email("a@b.com", "Hi", "Body")["message_id"] == "sent_1"
    print("MOCKED GMAIL PASSED")

    # 5. Outlook Mocked Graph API + Auth/Empty/Network States
    print("\n=== [MOCKED] 5. OUTLOOK INTEGRATION ===")
    ol_unauth = OutlookClient(token_provider=lambda interactive=False: (None, "not_configured", "Missing client_id"))
    assert ol_unauth.get_unread_count()["status"] == "not_configured"

    def _fake_graph(method, endpoint, token, payload=None):
        if "mailFolders/inbox?" in endpoint:
            return {"unreadItemCount": 2}
        if "inbox/messages" in endpoint:
            return {"value": [{"id": "o1", "subject": "DBMS Assignment", "from": {"emailAddress": {"address": "prof@uni.edu"}}, "receivedDateTime": "2026-12-07", "bodyPreview": "Due Friday"}]}
        if endpoint == "/me/messages":
            return {"id": "ol_draft_1"}
        if endpoint == "/me/sendMail":
            return {}
        return {}

    ol_ok = OutlookClient(token_provider=lambda interactive=False: ("fake_tok", "ok", ""), graph_requester=_fake_graph)
    assert ol_ok.get_unread_count()["unread_count"] == 2
    assert ol_ok.list_recent_emails()["emails"][0]["subject"] == "DBMS Assignment"
    assert ol_ok.create_draft("a@b.com", "Subj", "Body")["draft_id"] == "ol_draft_1"
    prep_ol = ol_ok.prepare_send_email("a@b.com", "Subj", "Body")
    assert prep_ol["needs_confirmation"] is True and prep_ol["action"] == "outlook_send"
    assert ol_ok.execute_send_email("a@b.com", "Subj", "Body")["ok"] is True
    print("MOCKED OUTLOOK PASSED")

    # 6. Router Integration
    print("\n=== [MOCKED] 6. PHASE 3 ROUTER INTENTS ===")
    ctx = ConversationContext()
    assert match_deterministic_intent("open Munnabhai Gaming on YouTube", ctx)[0] == "youtube_open"
    assert match_deterministic_intent("pause the video", ctx) == ("media_control", {"action": "pause"})
    assert match_deterministic_intent("how many unread emails do I have", ctx) == ("email_unread", {"provider": "gmail"})
    assert match_deterministic_intent("check my outlook emails", ctx) == ("email_list", {"provider": "outlook", "query": ""})
    assert match_deterministic_intent("draft an email to test@example.com subject Hello saying World", ctx)[0] == "email_draft"
    assert match_deterministic_intent("send an email to test@example.com subject Hello saying World", ctx)[0] == "email_send_request"
    print("MOCKED ROUTER PASSED")

    print("\n[SUCCESS] All Phase 3 Mocked & Keyring tests PASSED!")


def run_online_phase3_tests():
    print("\n=== [ONLINE] LIVE YOUTUBE & WEB SEARCH CHECK ===")
    yt_res = yt_mod.search_youtube("Munnabhai Gaming", target_type="channel", timeout=8.0)
    print(f"Live YouTube channel search ok={yt_res['ok']} status={yt_res['status']} count={len(yt_res.get('channels', []))}")
    assert yt_res["ok"] and len(yt_res["channels"]) >= 1, yt_res

    from modules.web_research import search_web_results
    web_res = search_web_results("Python 3.13 release notes", max_results=3, timeout=8.0)
    print(f"Live Web search ok={web_res['ok']} provider={web_res['provider']} count={len(web_res.get('results', []))}")
    assert web_res["ok"] and len(web_res["results"]) >= 1, web_res
    print("[SUCCESS] Live Online Phase 3 checks PASSED!")


if __name__ == "__main__":
    run_mocked_phase3_tests()
    if "--online" in sys.argv:
        run_online_phase3_tests()
