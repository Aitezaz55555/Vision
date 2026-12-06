# VISION — PHASE 6 WEB SEARCH, ONLINE RESEARCH & INTELLIGENT INFORMATION RETRIEVAL REPORT

**Date:** 2026-12-05  
**Environment:** Windows 11, Python 3.13.7 (64-bit), stdlib `urllib.request` / `xml.etree.ElementTree` / `html.parser`.  
**Git State:** Branch `main`, base HEAD `7c365ab`. Phases 1–5 and pre-existing uncommitted changes preserved; nothing pushed to GitHub.

---

## 1. Original Search Architecture

Previously, `modules/router.py` routed `"search"` / `"look up"` to `intent == "search"`, and `vision.py` called `modules/browser.py:search_web()`, which only launched `webbrowser.open("https://www.google.com/search?q=...")` and returned `"Searching Google for ..."`.

---

## 2. Root Causes Discovered

1. **No In-App Retrieval or Parsing:** `search_web()` never performed HTTP requests, never parsed search results or webpages, and never returned sources or citations to Ollama or the HUD.
2. **Current-Info Natural Language Queries Missed:** Phrases like `"What are the latest developments in robotics?"` or `"Find the best Python tutorials"` fell through to offline local chat.
3. **No Search Context for Follow-Ups:** `ConversationContext` did not retain `last_search_results`, so `"Explain the second result"` or `"Open the official documentation"` could not resolve against prior results.
4. **Bot-Challenge on DDG HTML:** Live probe showed `https://html.duckduckgo.com/html/` returned HTTP `202` bot-challenge, whereas Bing RSS (`?format=rss`), Wikipedia Search API (`en.wikipedia.org/w/api.php`), and DuckDuckGo Instant Answer (`api.duckduckgo.com`) all returned HTTP `200` cleanly.

---

## 3. Search Provider Selected & Justification

- **Primary:** **Bing RSS (`https://www.bing.com/search?q=...&format=rss`)** — returns clean HTTP `200` XML `<item>` entries with title, URL, description snippet, and `pubDate` without paid API keys, bot challenges, or new dependencies.
- **Fallbacks:** **Wikipedia Search API** and **DuckDuckGo Instant Answer API** (automatic fallback on non-rate-limit failures).

---

## 4. Files Modified / Created

- **Created:** `modules/web_research.py`, `tests/test_phase6_web_research.py`, `VISION_PHASE6_WEB_RESEARCH_REPORT.md`
- **Modified:** `modules/context.py`, `modules/router.py`, `vision.py`, `interface.py`, `vision_config.json`

---

## 5. Functions Modified / Added

- **`modules/web_research.py`:** `is_safe_public_url()`, `extract_domain()`, `_ReadableHTMLParser`, `search_bing_rss()`, `search_wikipedia()`, `search_duckduckgo_ia()`, `search_web_results()`, `fetch_webpage_text()`, `research_and_answer()`
- **`modules/context.py`:** `ConversationContext.__init__()` (`last_search_results`)
- **`modules/router.py`:** `match_deterministic_intent()` (search/research routing, query normalization, `search_followup`, `open_search_source`)
- **`vision.py`:** `execute_intent()` (`search`, `search_followup`, `open_search_source`), `process_command()` (`hud_status="RESEARCH COMPLETE"`)
- **`interface.py`:** `draw_holographic_input_bar()` (`SEARCHING`, `RETRIEVING RESULTS`, `READING SOURCES`, `ANALYZING INFORMATION`, `SEARCH ERROR`)

---

## 6. Search Implementation

- `search_web_results()` normalizes queries, uses a 30s TTL cache (`_SEARCH_CACHE`) to avoid duplicate rapid searches, deduplicates URLs, ranks authoritative domains (`.gov`, `.edu`, `docs.`, `wikipedia.org`, `developers.google.com`, etc.) higher, and explicitly distinguishes `ok`, `empty`, `rate_limited`, `network_error`, `malformed`, and `invalid_provider`.

---

## 7. Webpage Retrieval Implementation

- `fetch_webpage_text()` validates URLs with `is_safe_public_url()` (blocking `file://`, `javascript:`, `data:`, `localhost`, `127.0.0.1`, and private IPs), checks `Content-Type`, caps downloads at `180 KB`, strips `<script>/<style>/<nav>/<footer>/<header>/<aside>`, extracts `<title>` and publish meta dates, and sets `read_full_page=True` only when actual page text is extracted.

---

## 8. AI Research Integration

- `research_and_answer()` fetches up to 3 top pages concurrently (`ThreadPoolExecutor`), builds a bounded evidence block (`<= 3200 chars`) tagged as `[Page Excerpt]` or `[Search Snippet]`, and invokes Ollama with a strict grounding prompt requiring `[1]`/`[2]` citations and forbidding fabricated URLs/dates.
- When Ollama is offline, returns a clean deterministic summary labeled `Web search results (local AI synthesis unavailable)` alongside the full `Sources:` list.

---

## 9. Source Attribution Implementation

- Every researched response preserves numbered `[i] Title (domain) - URL` entries in `result` and stores them in `context.last_search_results` for follow-ups (`Explain the second result`) and safe browser opening (`Open the official documentation`).

---

## 10. UI Integration

- `interface.py` renders live backend states: `SEARCHING`, `RETRIEVING RESULTS`, `READING SOURCES`, `ANALYZING INFORMATION`, `RESEARCH COMPLETE`, and `SEARCH ERROR`.

---

## 11. Configuration & API-Key Requirements (`vision_config.json`)

- Added `web_search_enabled`, `web_search_provider` (`"bing_rss"`), `web_search_max_results` (`5`), `web_search_max_pages_to_read` (`3`), `web_search_timeout_sec` (`8.0`), and `web_search_api_key_env` (`"VISION_SEARCH_API_KEY"` — optional, no key required for default providers, never hardcoded).

---

## 12. Dependencies Added or Changed

- **Zero** new third-party dependencies added. Implemented purely with Python 3.13 standard library (`urllib`, `xml.etree.ElementTree`, `html.parser`, `ipaddress`, `concurrent.futures`).

---

## 13. Tests Performed and Exact Results (`tests/test_phase6_web_research.py`)

| Category | Test | Type | Result | Details |
|---|---|---|---|---|
| **A. Search** | Live Bing RSS (`MediaPipe official documentation`) & live Wikipedia (`Python programming language`) | **Live HTTP** | **PASSED** | Returned real `developers.google.com` & `wikipedia.org` results |
| **A. Errors** | Empty query, invalid provider, network `URLError`, `HTTP 429` rate limit | **Unit / Mocked `urlopen`** | **PASSED** | Truthful `empty`, `invalid_provider`, `network_error`, `rate_limited` |
| **B. Page Fetch & Safety** | Live `https://docs.python.org/3/` fetch; `file://`, `javascript:`, `127.0.0.1` blocks | **Live HTTP + Unit** | **PASSED** | Extracted `800` chars (`Python 3.15.2 documentation`); unsafe URLs blocked |
| **C–E. Pipeline & Follow-ups** | `process_command` live search -> `RESEARCH COMPLETE`, `"Explain the second result."`, `"Open the official documentation."`, mocked Ollama synthesis states | **Live Search + Mocked Browser/Ollama** | **PASSED** | `Result 2` explained, official docs URL opened, all HUD states observed |

---

## 14. Tests Not Performed

- Live Ollama `llama3.2:1b` grounded synthesis on retrieved web excerpts (Ollama server currently has 0 models pulled on this machine; tested with a mocked `ollama_generator`).

---

## 15. Remaining Limitations & Known Risks

- Some websites block automated Python `User-Agent` fetches (`HTTP 403`) or render content purely via client-side JavaScript; in those cases VISION honestly falls back to the search-result snippet (`[Search Snippet]`) without claiming the full page was read.

---

## 16. Git Diff Summary

- Created: `modules/web_research.py`, `tests/test_phase6_web_research.py`, `VISION_PHASE6_WEB_RESEARCH_REPORT.md`
- Modified: `modules/context.py`, `modules/router.py`, `vision.py`, `interface.py`, `vision_config.json`

---

## 17. Manual Testing Instructions

1. Launch VISION (`run_vision.bat` or `.venv\Scripts\python.exe vision.py`).
2. Type or say: `"Search for the official documentation of MediaPipe"` and observe `SEARCHING` -> `READING SOURCES` -> `RESEARCH COMPLETE` + clickable source URLs in the response.
3. Follow up with `"Explain the second result"` and `"Open the official documentation"`.
