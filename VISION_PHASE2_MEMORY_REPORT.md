# VISION — PHASE 2 PERSISTENT MEMORY & PERSONALIZATION REPORT

**Date:** 2026-12-03  
**Scope:** Unified SQLite Memory Architecture, Intelligent Extraction, Update/Correction Provenance, Relevant-Only Retrieval, Safe Backup/Migration, and Tests 1–10.  
**Git State:** Branch `main`, base HEAD `7c365ab`. Pre-existing uncommitted repairs and Phase 1 changes preserved; no `git reset`, `git restore`, or `git push` performed.

---

## 1. Existing Memory Architecture

Previously, VISION split memory across two uncoordinated stores:
- **SQLite (`data/vision_memory.db`):** Stored structured `memories` (`category`, `key`, `value`, `details`) and `conversation_turns`.
- **Legacy JSON (`data/memory.json` & root `memory.json`):** Stored `name`, `notes`, `project_notes`, and `last_conversation` (last 10 turns).

---

## 2. Problems Discovered

1. **Inconsistent Clearing (`clear_memory`):** Only cleared JSON (`save_memory(...)`), leaving SQLite `memories` intact.
2. **Duplicate Notes & Contradictions:** `add_note` appended blindly to JSON `notes`; `save_preference` wrote every preference to a single generic key (`preference/user_preference`), overwriting unrelated preferences while lacking typed preference slots.
3. **Full-DB Prompt Dumping:** `build_memory_context_prompt()` injected `list_all_memories()` into every Ollama prompt regardless of relevance.
4. **Unused `conversation_turns`:** `prepare_chat_messages()` never queried SQLite `get_recent_turns()` when `context.turns` was empty after restart.
5. **Over-broad Sensitive Substring Filter:** `is_sensitive()` used substring matching (`"pin"` in `"shopping"` / `"opinion"`), risking false blocks.
6. **Bulk Deletion Without Confirmation:** `clear_memory` executed immediately without confirmation.

---

## 3. New Architecture

- **Single Authoritative Store:** `data/vision_memory.db` (SQLite with WAL mode and `threading.RLock()`).
- **Extensible Categories:** `personal`, `preference`, `project`, `learning`, `note` (plus custom categories).
- **Provenance & Audit Trail:** `memory_history` table records `created`, `updated`, `corrected`, `restored`, and `deleted` transitions.
- **Relevant-Only Retrieval:** `retrieve_relevant_memories(query, limit=6)` scores active records by token overlap and category hints before injecting into `prepare_chat_messages()`.
- **Consistent Management:** `REMEMBER`, `RECALL`, `UPDATE`/`CORRECTION`, `FORGET`, and confirmed `CLEAR ALL` operate across SQLite and legacy JSON fallback so no hidden copies remain.

---

## 4. Files Modified

- `modules/memory_db.py`
- `modules/chat.py`
- `modules/router.py`
- `vision.py`
- `tests/test_phase2_memory.py` (new isolated verification suite)

---

## 5. Database Schema Changes

Additive, non-destructive upgrades in `modules/memory_db.py:init_memory_db()`:
- **`memories` table:** Added `status TEXT DEFAULT 'active'`, `source TEXT DEFAULT 'explicit'`, `supersedes_id INTEGER DEFAULT NULL`, `normalized_value TEXT DEFAULT ''`, and index `idx_memories_status`.
- **`memory_history` table:** Added `(id, memory_id, category, key, old_value, new_value, change_type, reason, changed_at)`.

---

## 6. Migration Strategy & Data Preservation

- Implemented `backup_memory_stores()` and `migrate_json_to_sqlite()` in `modules/memory_db.py`.
- Before any migration, timestamped backups of `data/vision_memory.db` and `data/memory.json` are created in `data/backups/backup_<timestamp>/` and verified with `PRAGMA integrity_check` and `json.load()`.
- Verified real user backup integrity (`verified: True`) during testing while keeping real user stores (`data/vision_memory.db`: `memories=0`, `turns=0`; `data/memory.json`: `notes=2`) **100% untouched**.

---

## 7. Memory Extraction Implementation

- `modules/router.py` routes recall questions (`What explanation style do I prefer?`, `What programming language do I prefer?`, `What project am I working on?`) to `recall_memory` BEFORE storage rules so questions never create memories.
- Explicit preference statements (`Remember that I prefer...`, `I now prefer...`) route to `save_preference` with smart slot mapping (`explanation_style`, `coding_language`, `java_class_style`, `formatting_style`, `user_preference`).
- Explicit corrections/updates (`I actually use Python 3.14, not Python 3.13.`, `I upgraded the project to Python 3.14.`) route to `update_memory` (`project/python_version`).
- Project names (`My project is called VISION.`) route to `save_memory_structured` (`project/project_name`).
- `is_sensitive()` upgraded to word-boundary regex (`SENSITIVE_WORD_RE`) + token/card patterns; confirmed blocking `sk-...` API keys.

---

## 8. Retrieval Implementation

- `retrieve_relevant_memories(query, limit=6)` tokenizes the user query (removing stopwords), boosts matching categories (`project`, `preference`, `learning`, `personal`), and ranks records by key/value/details overlap.
- `modules/chat.py:prepare_chat_messages()` calls `build_memory_context_prompt(query=user_prompt, limit=6)` inside a `try/except` block (so SQLite failures degrade gracefully without breaking chat) and restores `get_recent_turns(limit=6)` from SQLite when `context.turns` is empty.

---

## 9. Update and Correction Implementation

- `save_memory_detailed()` checks existing `(category, key)` records and `normalized_value` duplicates:
  - Identical active value -> returns `(True, "unchanged")` (zero duplicates).
  - Changed value -> updates active record in place, records `old_value -> new_value` in `memory_history` with `change_type` (`updated` or `corrected`), preventing contradictory active preferences.

---

## 10. Deletion Implementation

- **`FORGET` (`forget_memory`):** Deletes matching active records from SQLite (logging to `memory_history`) and removes matching entries from `data/memory.json` notes/name.
- **`CLEAR ALL` (`clear_memory`):** Arms `context.set_confirmation("clear_all_memory", {}, ...)` requiring explicit user confirmation (`yes`/`confirm`). Upon confirmation, clears all SQLite `memories` AND clears `name`, `notes`, and `project_notes` in `data/memory.json` while preserving `conversation_turns`.

---

## 11. Persistence Verification

- Verified across simulated application restart (`vision.context.turns.clear()` + `init_memory_db(test_db)`): stored preferences persisted in SQLite and remained immediately retrievable.

---

## 12. Test Results (`tests/test_phase2_memory.py` — Disposable Temp DB)

| Test | Scenario | Status | Evidence |
|---|---|---|---|
| **TEST 1** | New memory (`Remember that I prefer concise explanations.`) | **PASSED** | Stored `preference/explanation_style = concise explanations`. |
| **TEST 2** | Retrieval (`What explanation style do I prefer?`) | **PASSED** | Returned `concise explanations` from SQLite. |
| **TEST 3** | Update (`I now prefer detailed explanations.`) | **PASSED** | Updated active record to `detailed explanations`; 1 active pref; `memory_history` logged `updated`. |
| **TEST 4** | Duplicate prevention | **PASSED** | Re-submitting same preference returned `already have that preference`; count stayed 1. |
| **TEST 5** | Persistence across restart | **PASSED** | Clearing in-memory context and re-init DB retained `detailed explanations`. |
| **TEST 6** | Correction (`I actually use Python 3.14, not Python 3.13.`) | **PASSED** | Updated `project/python_version` to `Python 3.14`; `memory_history` logged `corrected`. |
| **TEST 7** | Forget (`Forget my explanation preference.`) | **PASSED** | Deleted `explanation_style`; absent from active retrieval. |
| **TEST 8** | Clear all (`Clear all memories` -> `yes`) | **PASSED** | Required confirmation; cleared both SQLite `memories` and JSON `notes`/`name`. |
| **TEST 9** | Normal chat (`What is gravity?`) | **PASSED** | Completed chat without creating unnecessary memories. |
| **TEST 10** | Memory DB failure (`OperationalError`) | **PASSED** | Logged `[Chat Memory Warning]` and completed `prepare_chat_messages()` cleanly. |
| **Bonus** | Sensitive credential blocking & real data check | **PASSED** | Blocked `sk-...` API key; real `data/vision_memory.db` & `data/memory.json` untouched. |

- **Not Performed:** Live end-to-end Ollama LLM generation grounded in retrieved memories (Ollama server has 0 models pulled on this machine; `TEST 9` used a mocked `stream_ollama_tokens` generator).

---

## 13. Remaining Limitations

1. Live Ollama inference with retrieved memory injection requires pulling `llama3.2:1b` (`ollama pull llama3.2:1b`).
2. Existing `data/memory.json` (2 legacy notes) was backed up and left untouched; user can run `migrate_json_to_sqlite()` when ready to import legacy notes into SQLite.
3. Microphone / audio concurrency (`Phase 3`) was intentionally not modified in this phase.

---

## 14. Git Diff Summary

- Modified: `modules/memory_db.py`, `modules/chat.py`, `modules/router.py`, `vision.py`
- Added: `tests/test_phase2_memory.py`, `VISION_PHASE2_MEMORY_REPORT.md`
- Pre-existing uncommitted audio-pipeline edits remain preserved; nothing pushed to GitHub.
