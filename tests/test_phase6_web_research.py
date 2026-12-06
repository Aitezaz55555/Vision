"""
VISION Phase 6 Web Search, Webpage Retrieval & AI Research Verification Suite
Tests BOTH real live HTTP search/page retrieval and deterministic error/follow-up/AI scenarios.
"""

import json
import os
import shutil
import sys
import tempfile
import urllib.error
import urllib.request

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import modules.web_research as wr
from modules.router import match_deterministic_intent
import modules.memory_db as memory_db
import vision


def run_phase6_tests():
    # =========================================================
    # A. LIVE & ERROR SEARCH TESTS
    # =========================================================
    print("=== A. LIVE & ERROR SEARCH TESTS ===")
    # 1. Empty & invalid provider
    assert wr.search_web_results("")["status"] == "empty"
    assert wr.search_web_results("python", provider="nonexistent")["status"] == "invalid_provider"

    # 2. Live Bing RSS search
    res_live = wr.search_web_results("official documentation of MediaPipe", provider="bing_rss", max_results=4, use_cache=False)
    assert res_live["ok"] and len(res_live["results"]) >= 1, res_live
    print(f"LIVE BING RSS PASSED -> {len(res_live['results'])} results (top: {res_live['results'][0]['domain']})")

    # 3. Live Wikipedia search
    res_wiki = wr.search_web_results("Python programming language", provider="wikipedia", max_results=3, use_cache=False)
    assert res_wiki["ok"] and len(res_wiki["results"]) >= 1, res_wiki
    print(f"LIVE WIKIPEDIA PASSED -> {len(res_wiki['results'])} results")

    # 4. Network error & rate limit (mocked)
    orig_urlopen = urllib.request.urlopen
    try:
        urllib.request.urlopen = lambda *a, **kw: (_ for _ in ()).throw(urllib.error.URLError("offline"))
        res_net = wr.search_web_results("test offline", provider="bing_rss", use_cache=False)
        assert not res_net["ok"] and res_net["status"] == "network_error", res_net

        urllib.request.urlopen = lambda *a, **kw: (_ for _ in ()).throw(urllib.error.HTTPError("https://x", 429, "Too Many Requests", {}, None))
        res_429 = wr.search_web_results("test 429", provider="bing_rss", use_cache=False)
        assert not res_429["ok"] and res_429["status"] == "rate_limited", res_429
    finally:
        urllib.request.urlopen = orig_urlopen
    print("NETWORK ERROR & RATE LIMIT TESTS PASSED")

    # =========================================================
    # B. WEBPAGE RETRIEVAL & SAFETY TESTS
    # =========================================================
    print("\n=== B. WEBPAGE RETRIEVAL & SAFETY TESTS ===")
    # Safe live webpage fetch
    page_live = wr.fetch_webpage_text("https://docs.python.org/3/", max_bytes=120_000, max_chars=800, timeout=8.0)
    assert page_live["ok"] and page_live["read_full_page"] and len(page_live["text"]) > 50, page_live
    print(f"LIVE PAGE FETCH PASSED -> title='{page_live['title'][:40]}', chars={len(page_live['text'])}")

    # Unsafe URLs blocked
    for bad_u in ("file:///C:/Windows/win.ini", "javascript:alert(1)", "http://127.0.0.1:11434/api/tags"):
        bad_p = wr.fetch_webpage_text(bad_u)
        assert not bad_p["ok"] and not bad_p["read_full_page"], f"Unsafe URL not blocked: {bad_u}"
    print("URL SAFETY & SSRF BLOCK TESTS PASSED")

    # =========================================================
    # C, D, E. AI RESEARCH, ROUTING, FOLLOW-UP & UI STATE TESTS
    # =========================================================
    print("\n=== C, D, E. AI RESEARCH, FOLLOW-UP & PIPELINE TESTS ===")
    # Routing check: normal chat must NOT trigger search
    assert match_deterministic_intent("What is gravity?", vision.context)[0] != "search"
    assert match_deterministic_intent("What are the latest developments in robotics?", vision.context)[0] == "search"
    assert match_deterministic_intent("Search the latest AI news.", vision.context)[0] == "search"

    tmp_dir = tempfile.mkdtemp(prefix="vision_p6_test_")
    orig_db = memory_db.DB_PATH
    orig_mem = vision.MEMORY_FILE
    orig_state = vision.STATE_JSON_FILE
    orig_spoken = vision.context.spoken_responses_enabled
    orig_wb_open = vision.webbrowser.open
    orig_check_ollama = vision.check_ollama_status

    try:
        test_db = os.path.join(tmp_dir, "p6.db")
        memory_db.DB_PATH = test_db
        memory_db.init_memory_db(test_db)
        vision.MEMORY_FILE = os.path.join(tmp_dir, "p6.json")
        vision.STATE_JSON_FILE = os.path.join(tmp_dir, "p6_state.json")
        vision.context.spoken_responses_enabled = False
        vision.context.last_search_results = []
        vision.check_ollama_status = lambda auto_start=False: {"ok": False, "status": "connection_error"}

        # End-to-end live search through process_command (with Ollama offline fallback)
        vision.process_command("Search for the official documentation of MediaPipe", input_method="text", request_id="p6_req_1")
        with open(vision.STATE_JSON_FILE, "r", encoding="utf-8") as f:
            st1 = json.load(f)
        assert st1["hud_status"] == "RESEARCH COMPLETE", st1
        assert "Sources:" in st1["result"] and "http" in st1["result"]
        assert len(vision.context.last_search_results) >= 1

        # Follow-up: "Explain the second result."
        if len(vision.context.last_search_results) >= 2:
            vision.process_command("Explain the second result.", input_method="text", request_id="p6_req_2")
            with open(vision.STATE_JSON_FILE, "r", encoding="utf-8") as f:
                st2 = json.load(f)
            assert "Result 2:" in st2["result"], st2

        # Open source: "Open the official documentation." (mock browser launch)
        opened_urls = []
        vision.webbrowser.open = lambda u: opened_urls.append(u) or True
        vision.process_command("Open the official documentation.", input_method="text", request_id="p6_req_3")
        assert len(opened_urls) == 1 and opened_urls[0].startswith("http"), opened_urls

        # Grounded AI synthesis test (mocked Ollama generator)
        states_obs = []
        res_ai = wr.research_and_answer(
            "Python 3.13 features",
            config=vision.CONFIG,
            state_callback=lambda st, **kw: states_obs.append(kw.get("hud_status")),
            ollama_generator=lambda msgs: "Python 3.13 introduces an experimental free-threaded mode [1].",
        )
        assert res_ai["ok"] and "Sources:" in res_ai["full_response"]
        assert "SEARCHING" in states_obs and "READING SOURCES" in states_obs and "ANALYZING INFORMATION" in states_obs and "RESEARCH COMPLETE" in states_obs

        print("AI RESEARCH, FOLLOW-UP, OPEN SOURCE & HUD STATES PASSED")
        print("\n[SUCCESS] All Phase 6 tests PASSED!")
    finally:
        memory_db.DB_PATH = orig_db
        vision.MEMORY_FILE = orig_mem
        vision.STATE_JSON_FILE = orig_state
        vision.context.spoken_responses_enabled = orig_spoken
        vision.webbrowser.open = orig_wb_open
        vision.check_ollama_status = orig_check_ollama
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    run_phase6_tests()
