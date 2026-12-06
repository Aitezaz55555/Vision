# VISION — PHASE 1 CONTROLLED REPAIR REPORT

**Date:** 2026-12-03  
**Scope:** Phase 1A (Restore Text Chat & Decouple TTS), Phase 1B (Repair HUD Request Delivery), Phase 1C (Verify Ollama), Phase 1D (Memory Investigation & Consistency Plan).  
**Git State:** Branch `main`, base HEAD `7c365ab` ("Fix Smart App Control Bad Image 0xc0e90002, eliminate white window hang, add continuous voice wake listener, and upgrade search bar HUD aesthetic"). Pre-existing uncommitted audio-pipeline repairs in `vision.py`, `interface.py`, and `modules/` were preserved untouched; no `git reset`, `git restore`, or `git push` was performed, and no memory files or databases were modified.

---

## 1. Root Causes Discovered

1. **Text Response Coupled to TTS Success (Phase 1A):**
   - `vision.py:stream_conversational_response()` passed the Ollama sentence stream directly into `tts_manager.speak_stream(sentence_gen)`.
   - `modules/tts_stream.py:speak_stream()` only appended sentences to `accumulated_sentences` after `_synthesize_sentence()` succeeded and the audio path was dequeued for playback.
   - Consequently, if TTS synthesis failed or was cancelled, Ollama-generated text was discarded and never reached `vision_state.json` or the HUD.
   - Additionally, `StreamingTTSManager` invoked `state_callback("speaking", result=sentence)` per sentence, overwriting full results, and `speak()` in silent mode overwrote `error` states with `response_ready`.
2. **Fragile Single-File HUD Mailbox & Unserialized Execution (Phase 1B):**
   - `interface.py:submit_text_input()` wrote non-atomically (`open(..., "w")`) to a single shared `data/user_query.json` file.
   - `vision.py:user_query_poller()` polled the file without deleting or acknowledging it, silently swallowed all exceptions (`except Exception: pass`), replayed stale leftover queries on backend restart, and spawned uncoordinated daemon threads for every request—allowing concurrent requests to overwrite each other and race on `context`, `tts_manager`, and `data/vision_state.json`.
   - `interface.py` deduplicated replies solely by `cur_reply != last_recorded_reply`, suppressing repeated identical replies.
3. **Ollama Availability & Opaque Diagnostics (Phase 1C):**
   - Live probe of `http://127.0.0.1:11434/api/tags` failed with `WinError 10061` (`ConnectionRefusedError` — `ollama.EXE` is installed at `%LOCALAPPDATA%\Programs\Ollama\ollama.EXE`, but the server is stopped and neither `%USERPROFILE%\.ollama\models` nor `OllamaModels\` contains pulled model manifests).
   - Previously, `get_installed_ollama_models()` caught all exceptions and returned `[]`, hiding whether Ollama failed to connect, timed out, or had no models installed.
4. **Split Memory Stores (Phase 1D — Investigation Only):**
   - Long-term structured memories (`personal`, `preference`, etc.) and `conversation_turns` are stored in SQLite (`data/vision_memory.db`), while notes, `project_notes`, and `last_conversation` (last 10 turns) are stored in legacy JSON (`data/memory.json`).
   - `vision.py` `clear_memory` only clears JSON (`save_memory(...)`), leaving SQLite records intact (`memories` still injected into `modules/chat.py:prepare_chat_messages()` via `build_memory_context_prompt()`).
   - `add_note` appends to JSON without deduplication; `save_preference` upserts a single fixed key (`preference/user_preference`) in SQLite; `prepare_chat_messages()` does not read SQLite `conversation_turns`.

---

## 2. Files Modified

- `vision.py`
- `interface.py`
- `modules/chat.py`
- `modules/tts_stream.py`
- `tests/test_phase1_text_chat.py` (new isolated verification suite)

*(Note: Pre-existing uncommitted audio-pipeline changes in `vision.py`, `interface.py`, `modules/stt.py`, `modules/clap.py`, etc. were preserved, so no mixed commit was forced.)*

---

## 3. Functions Modified

- **`vision.py`:** `_atomic_write_json()`, `set_vision_state()`, `_tts_state_callback()`, `speak()`, `check_ollama_status()` (new), `stream_conversational_response()`, `process_command()`, `_command_worker_loop()` (new), `_ensure_hud_worker_started()` (new), `_handle_hud_control_action()` (new), `user_query_poller()`
- **`interface.py`:** `_atomic_write_json()` (new), `dispatch_hud_action()`, `submit_text_input()`, `draw_holographic_input_bar()`, main loop chat-history sync
- **`modules/chat.py`:** `stream_ollama_tokens()`
- **`modules/tts_stream.py`:** `StreamingTTSManager.__init__()`, `StreamingTTSManager.speak_stream()`

---

## 4. Explanation of Each Modification

1. **Decoupled Text Delivery (`vision.py`, `modules/tts_stream.py`):**
   - `stream_conversational_response()` now collects every sentence yielded by `split_stream_into_sentences()` into `generated_sentences` independently of TTS.
   - As soon as AI generation completes, `full_reply` is saved to `context` and `save_conversation()` and immediately published to the HUD via `set_vision_state("response_ready", ..., request_id=request_id, hud_status="RESPONSE READY")`.
   - TTS runs concurrently via a feeder queue in a separate `try/except` thread; if TTS fails, `tts_error` is written separately to `vision_state.json` while `result` remains intact and visible.
   - `_tts_state_callback()` uses `preserve_result=True` so speaking animations do not overwrite `result` or `request_id`.
   - `speak_stream()` records `self.last_error` and accumulates all yielded sentences regardless of synthesis/playback errors.
2. **Atomic Per-Request Queue & Serialized Worker (`interface.py`, `vision.py`):**
   - `interface.py:submit_text_input()` generates a monotonic `query_id` and atomically writes `data/requests/{query_id}.json` via temp file + `os.replace()`.
   - `user_query_poller()` clears stale leftover request files on startup, polls `data/requests/` in chronological order, removes each consumed file, logs any parse errors instead of hiding them, and enqueues requests onto `_hud_command_queue`.
   - A single `_command_worker_loop` thread executes requests sequentially, eliminating concurrent races on `context`, `tts_manager`, and `vision_state.json`.
   - `interface.py` now displays real backend `hud_status` (`IDLE`, `PROCESSING`, `GENERATING RESPONSE`, `RESPONSE READY`, `ERROR`) and tracks `(request_id, result)` so repeated identical answers are never dropped.
3. **Explicit Ollama Diagnostics (`vision.py`, `modules/chat.py`):**
   - Added `check_ollama_status(auto_start=True)` and `error_out` in `stream_ollama_tokens()` to explicitly distinguish `connection_error`, `timeout`, `model_unavailable`, and `ok`.

---

## 5. Before-and-After Architecture

**Before:**
```text
interface.py --(non-atomic overwrite)--> data/user_query.json
  --> user_query_poller (swallows errors, spawns uncoordinated threads)
  --> stream_conversational_response --> tts_manager.speak_stream
  --> [if TTS fails, full_reply is empty/lost] --> data/vision_state.json
```

**After:**
```text
interface.py --(atomic temp+replace)--> data/requests/<ts>_<pid>_<seq>.json
  --> user_query_poller (clears stale on boot, logs errors, enqueues)
  --> _command_worker_loop (single serialized worker)
  --> check_ollama_status() -> stream_ollama_tokens() -> generated_sentences[]
  --> IMMEDIATELY publishes result + request_id + hud_status="RESPONSE READY"
  --> INDEPENDENTLY triggers TTS (errors written to tts_error only)
```

---

## 6. Ollama Diagnostic Results

- **Executable:** `C:\Users\syeda\AppData\Local\Programs\Ollama\ollama.EXE` (installed).
- **Endpoint Check (`http://127.0.0.1:11434/api/tags`):** `ConnectionRefusedError: [WinError 10061]` — server is currently not running.
- **Models on Disk:** `%USERPROFILE%\.ollama\models\manifests\registry.ollama.ai\library` does not exist (`none`), and `OllamaModels\manifests` / `OllamaModels\blobs` have `0` files.
- **Conclusion:** Ollama is installed, but the daemon is stopped and `llama3.2:1b` has not been pulled yet. The backend now surfaces this exact diagnostic to the HUD instead of hanging or showing a generic failure.

---

## 7. Text-Chat, TTS Independence & Mailbox Test Results (`tests/test_phase1_text_chat.py`)

All tests ran in an isolated temporary directory so zero user memory files or databases were touched.

| Test | Description | Status | Notes |
|---|---|---|---|
| **TEST 1** | Submit `"Hello Vision"` via `submit_text_input()` | **PASSED (with simulated Ollama stream)** | Delivered `"Hello Sir. All systems are operational."` to HUD state (`response_ready`). Live inference not run because Ollama has 0 models pulled. |
| **TEST 2** | Simulate TTS failure (`RuntimeError` in `speak_stream`) | **PASSED** | Text `"Text survives TTS failure."` remained in `result`; `tts_error` reported separately. |
| **TEST 3** | Submit 3 sequential messages rapidly | **PASSED** | All 3 queued in `data/requests/` and processed in exact order without overwrite. |
| **TEST 4** | Submit 2nd message while 1st is processing | **PASSED** | Serialized execution verified: `start 1 -> end 1 -> start 2 -> end 2`. |
| **TEST 5** | Live disconnected Ollama (`127.0.0.1:11434` stopped) | **PASSED (live)** | `check_ollama_status` returned `connection_error`; HUD state set to `error` / `ERROR` with actionable message. |
| **TEST 6** | Restore Ollama & recover without restart | **PASSED (simulated ready)** | After `connection_error`, next submission succeeded cleanly once Ollama ready state was restored. |
| **TEST 7** | Inspect existing memory data before & after | **PASSED (live)** | `memories=0, turns=0, data_notes=2, data_conv=10, root_notes=0` — 100% unchanged. |

- **Tests Requiring User Interaction / Live Model:**
  - Live end-to-end OpenCV HUD typing + live Ollama `llama3.2:1b` inference once the user starts Ollama and pulls `llama3.2:1b` (`ollama pull llama3.2:1b`).

---

## 8. Memory Data Preservation & Consistency Plan (Phase 1D)

- **Verified Untouched:** `data/vision_memory.db` (`memories: 0`, `conversation_turns: 0`), `data/memory.json` (`notes: 2`, `last_conversation: 10`), `memory.json` (`notes: 0`, `last_conversation: 0`).
- **Recommended Migration Plan (for future phase):**
  1. Designate `data/vision_memory.db` (SQLite) as the single canonical store for personal facts, preferences, notes, and conversation turns.
  2. One-time idempotent import of `data/memory.json` `notes` and `name` into SQLite `memories` (with normalized-text deduplication and a pre-migration `.bak` copy of `data/memory.json`).
  3. Update `clear_memory`, `clear_notes`, and `forget_memory` in `vision.py` to delete from both SQLite and legacy JSON fallback.
  4. Update `modules/chat.py:prepare_chat_messages()` to restore recent turns from SQLite `get_recent_turns()` when `context.turns` is empty.

---

## 9. Remaining Problems & Recommended Next Phase

1. **Ollama Model Pull:** User needs to start Ollama and run `ollama pull llama3.2:1b` (not pulled automatically per Phase 1 rules).
2. **Microphone & Audio Concurrency (Next Phase):** Consolidate `ClapDetector`, wake-word listener, calibration, and `active_source` under a single audio coordinator; investigate `0xC0000005` native crash separately.
3. **Memory Unification:** Execute the Phase 1D SQLite migration plan after approval.

**STOPPING AFTER PHASE 1** as instructed, awaiting review before proceeding to microphone, TTS reliability, or memory migration.
