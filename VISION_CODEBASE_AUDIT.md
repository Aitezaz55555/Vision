# VISION Codebase Audit and Root-Cause Investigation

**Audit date:** 25 November 2026 (Asia/Kolkata)  
**Scope:** Current local project folder and the configured GitHub repository, `https://github.com/Aitezaz55555/Vision`.  
**Mode:** Investigation only. No application source, configuration, memory, database, logs, or launcher files were changed. This report is the only new file.

## Executive summary

The project is a two-process Windows desktop assistant: `vision.py` runs the Python assistant/backend and `interface.py` runs a separate OpenCV-rendered HUD. The HUD and backend communicate through JSON files in `data/`, rather than a socket or in-process callback. Voice capture uses PyAudio/SpeechRecognition with a shared PyAudio singleton, an always-on clap stream, and background wake-word listening. Local Whisper is optional in code but absent from the current environment; Google Speech Recognition is the practical fallback. Ollama supplies chat responses; Edge-TTS plus Windows synthesis/playback fallbacks are intended to speak them. Hand tracking is a separate camera worker in the interface process.

The strongest source-level explanation for “typed question produces no visible answer” is a coupling between chat generation and TTS success: the Ollama stream is consumed by `StreamingTTSManager`, and the accumulated response returned for display only includes sentences whose synthesis file was successfully queued for playback. When synthesis fails, generated text can be lost from the result field. Separately, the HUD writes each submission to one shared `data/user_query.json` file, and the backend poller silently ignores parse/read exceptions and starts one uncoordinated thread per request. That protocol has no acknowledgement, retry, atomic replacement, or queue; rapid submissions, a partial read, or stale file can be lost/replayed. These are concrete weaknesses, but the actual reported UI failure was not reproduced because running the end-to-end tests would require microphone/speaker/model interaction and could write to user data.

The current local Git checkout has a significant set of uncommitted repairs. The working tree is on `main`, HEAD `7c365ab` (“Fix Smart App Control Bad Image 0xc0e90002, eliminate white window hang, add continuous voice wake listener, and upgrade search bar HUD aesthetic”), and `origin` points to the supplied GitHub repository. `origin/main` is recorded at the same local commit in this checkout. The recent local history also contains the SQLite memory, Whisper, HUD text input, and Windows automation upgrade. The current public repository page shows the `main` branch and the same project layout; the audit did not fetch or reset remote refs.

Most important confirmed findings:

1. **Text chat result display depends on successful TTS synthesis.** Ollama text is generated into a sentence iterator passed to TTS; only sentences with generated audio paths are accumulated and returned to the UI. Failed speech synthesis can therefore make working text generation appear broken.
2. **HUD text transport is a single, non-atomic file mailbox with silent backend failure.** The interface overwrites one JSON file, the poller reads it without an acknowledgement, and the poller’s outer exception handler suppresses all errors. The backend also starts a new independent command thread for each query.
3. **Current Ollama service is not reachable.** A read-only request to `127.0.0.1:11434/api/tags` timed out on the audit machine. This is direct evidence for the current runtime snapshot, not proof of a permanent Ollama installation failure.
4. **Local Whisper is unavailable in the current environment and its failure is sticky.** `faster-whisper` and `av` are not installed, and once initialization fails `_whisper_failed` prevents another attempt for the life of that process. Google transcription remains a network-dependent fallback; the SAPI transcription function is a stub and is not called by the unified transcription function.
5. **Memory is split across SQLite and legacy JSON, with inconsistent clearing.** Chat prompts read SQLite permanent memories and legacy JSON notes, but the “clear memory” action only clears JSON; it leaves SQLite memories in place. Appending notes is not deduplicated.

## Evidence boundaries and classification

- **CONFIRMED** means directly visible in the current source or observed in a safe, read-only runtime query.
- **PARTIALLY CONFIRMED** means source evidence supports the failure mode, but the exact user symptom or hardware-dependent cause was not reproduced.
- **UNCONFIRMED** means no current evidence establishes it. Historical reports are not treated as present-day facts.
- **NOT REPRODUCIBLE** means the audit did not attempt the potentially disruptive or hardware-dependent test. It does not mean the reported failure is false.

Source findings below describe this local checkout, including its uncommitted edits. Runtime version and Ollama observations are from this environment on the audit date. No microphone, speaker, camera, live model inference, or full UI submission test was performed.

## 1. Project architecture

```text
run_vision*.bat / run_vision_silent.vbs
            |
            v
        vision.py  (backend, command router, audio, Ollama, memory)
          |   ^
          |   | data/vision_state.json (backend writes; HUD reads)
          |   | data/user_query.json (HUD writes; backend polls)
          v
        interface.py (separate OpenCV window, text input and HUD)

voice capture: ClapDetector + wake listener + active SpeechRecognition capture
chat: deterministic intent router -> Ollama token stream -> TTS sentence pipeline
memory: SQLite data/vision_memory.db + legacy data/memory.json / root memory.json
vision: interface process -> OpenCV camera -> MediaPipe Tasks hand detector
search: deterministic route -> browser URL opened in user's default browser
```

The `modules/` package contains the router, chat/context, STT, TTS, clap detector, hand tracker, particle renderer, browser, file and app helpers, Windows automation, startup, reminders, and SQLite memory. `modules/__init__.py` uses lazy exports to reduce eager imports. `vision.py` imports most service modules and owns process-level configuration/state. `interface.py` owns rendering and a file-based HUD input mailbox. There is no dedicated frontend/backend network API.

## 2. Intended features versus current implementation

| Capability | Current source implementation | Audit status |
|---|---|---|
| Local chat | Ollama `/api/tags` checks, model selection, `ollama.chat(..., stream=True)` | Implemented; service currently unreachable at runtime check |
| Typed HUD | OpenCV keyboard/mouse handler writes `data/user_query.json`; backend polls and calls `process_command` | Implemented with fragile mailbox and no acknowledgement |
| Voice activation | Clap detector, background wake listener, push-to-talk HUD action, active listening loop | Implemented, but shared-device contention and runtime hardware remain unverified |
| Speech recognition | faster-whisper if installed/ready, then Google language cascade | Whisper unavailable here; Google depends on network; SAPI path is a stub |
| Spoken replies | Edge-TTS, native Windows SAPI/OneCore fallbacks, pygame and PowerShell playback | Implemented, but end-to-end audio not verified; response-display coupling is a bug |
| Persistent memory | SQLite structured records and conversation table; legacy JSON for notes and recent chat | Implemented in two stores; clear/retrieval semantics inconsistent |
| Web search | Opens Google or YouTube result URL using `webbrowser.open` | Browser launch only; no result retrieval, summarization, or citations |
| Hand tracking | Camera capture, MediaPipe Tasks if available, gestures, telemetry and PIP | Implemented; native DLL/camera hardware not tested |
| PC automation | Allowlisted application/system actions, files, volume, battery, screenshots, WhatsApp confirmation flows | Partial feature set; external desktop actions not tested |
| Gmail/calendar/weather/current news | No implemented integration found in current module layout | Not implemented |
| USB portability | Relative project-root launchers and optional portable Ollama model dir | Partial; one VBS fallback contains a user-specific Downloads path |

## 3. Git state and repository relationship

- Branch: `main`.
- Local HEAD: `7c365ab`, also shown by this checkout as `origin/main`.
- Remote `origin`: `https://github.com/Aitezaz55555/Vision.git` (fetch and push).
- An `upstream` remote also exists: `https://github.com/shaikhtaha258-maker/VISION-1.2.git`.
- Recent commits include `0bfccbe` (“Major Upgrade: Fast Startup, Faster-Whisper Listening, SQLite Permanent Memory, Holographic Text Input HUD, Windows App Automation and WhatsApp Integration”) and `19fea11` (persistent updated conversation memory and application runtime state).
- Working tree is **not clean**. Modified tracked files: `data/vision_state.json`, `interface.py`, `modules/__init__.py`, `modules/app_automation.py`, `modules/clap.py`, `modules/hand_tracking.py`, `modules/memory_db.py`, `modules/router.py`, `modules/stt.py`, `modules/tts_stream.py`, `modules/whatsapp.py`, `vision.py`, `vision_config.json`.
- Untracked files include `tests/create_desktop_shortcut.bat`, `tests/diag_microphone.py`, `tests/diag_tts.py`, `tests/test_cycle.py`, `tests/test_pipeline.py`, `tests/test_speak.py`, `tests/test_startup_run.py`, and `tests/test_startup_sequence.py`.
- `git diff --stat` showed about 874 insertions and 349 deletions across nine tracked files. The source changes are substantial and appear to include active repair work; they were preserved. Four other entries were marked modified by `git status` but did not appear in that `git diff --stat` snapshot; inspect those individually before any future staging.

## 4. Module-by-module inspection

| File(s) | Role and findings |
|---|---|
| `vision.py` | Entry point and orchestration: configuration, state files, audio capture, Ollama service/model checks, TTS manager, memory compatibility layer, command execution, HUD poller, activation and main loop. Highest integration risk because it starts several long-lived threads and shares module-level state. |
| `interface.py` | Separate OpenCV HUD; reads JSON status; renders text history/input; submits typed queries and buttons through `data/user_query.json`. Mouse and Enter both call `submit_text_input`; printable key handling accepts only ASCII codes 32–126. |
| `modules/router.py` | Regex-first deterministic routing for chat, search, memory, files, applications, system actions, reminders, and WhatsApp. Generic unhandled text falls through to chat. The search route opens a browser search; it does not retrieve search content. |
| `modules/chat.py` | Builds Ollama messages using in-memory context plus SQLite memory prompt and JSON name/notes. Streams tokens. SQLite `conversation_turns` retrieval helper is not used by `prepare_chat_messages`; persistent conversations are not restored into active chat context from the database. |
| `modules/context.py` | Short-term context and follow-up augmentation. Context persistence is process-local; old dialogue is separately written to JSON/SQLite. |
| `modules/stt.py` | Shared PyAudio singleton and `PersistentMicrophone`; async faster-whisper initialization; Google recognition cascade. Whisper failure is sticky. `transcribe_sapi_fallback()` returns `""` and is not in `transcribe_audio()` fallback chain. |
| `modules/clap.py` | Background 44.1 kHz input stream for clap detection using shared PyAudio. `pause()` calls `stop_stream()` but leaves the stream open; `resume()` restarts it. Cleanup occurs only at stop/failure. |
| `modules/tts_stream.py` | Edge-TTS with a 5-second timeout, native SAPI/OneCore synthesis fallbacks, pygame playback with `unload()`, PowerShell MediaPlayer fallback, temporary file tracking, global stop/voice-monitor threads. Cleanup errors are still swallowed. `speak_stream()` returns only sentences whose audio files entered the playback queue. |
| `modules/memory_db.py` | SQLite DB at fixed `data/vision_memory.db`; creates tables at import; `UNIQUE(category,key)` and upsert enable updates. The same DB stores permanent memories and a conversation table. Sensitive-data check uses substring matching, which can over-block ordinary words. |
| `modules/hand_tracking.py` | Camera detection, MediaPipe native loading probe, Tasks hand detector, gesture recognition and telemetry. Current local edits allow camera operation when MediaPipe is restricted, but the camera fallback does not update `preview_frame`, so the HUD PIP remains blank in this mode. |
| `modules/particles.py` | Particle physics, gesture response and ripple effects. No backend integration issue identified by static inspection. |
| `modules/browser.py` | Safe URL validation, known-site opening and Google/YouTube URL launch. Does not fetch or parse search results. |
| `modules/files.py` | File lookup, open/list and document summarization helpers. Access is local and helper-specific; no general document corpus index found. |
| `modules/apps.py`, `modules/app_automation.py` | App discovery/launch and window control. App automation helpers are allowlisted in design; actual desktop automation was not exercised. |
| `modules/whatsapp.py` | WhatsApp launch/contact/message/call helper with confirmation payloads for sending/calling. Desktop behavior requires user session/UI and was not tested. |
| `modules/system.py` | Volume, brightness, lock/shutdown, battery, performance and screenshot helpers. Potentially sensitive methods exist; shutdown/restart paths have a confirmation route. Not executed. |
| `modules/startup.py`, `modules/instance_lock.py` | Startup folder/VBS management and single-instance lock. Launcher behavior was not run because it starts application processes. |
| `modules/reminders.py`, `modules/sound.py` | Local reminders and chimes. Timers/audio not exercised. |
| `run_vision.bat`, `run_vision_portable.bat`, `run_vision_silent.vbs`, `setup_windows.bat`, `manage_startup.bat`, `stop_vision.bat` | Windows launch/setup/startup/stop scripts. Project-root relative paths are generally used; `run_vision_silent.vbs` contains a hardcoded `%USERPROFILE%\Downloads\Vision` fallback. Launch scripts were inspected, not executed. |
| `requirements*.txt`, `vision_config.json` | Loose dependency ranges, including unbounded `opencv-python>=4.8.0`, `numpy>=1.26.0`, and `mediapipe>=0.10.0`. Config selects `llama3.2:1b`, default local Ollama URL, automatic clap threshold, and no explicit mic device. |
| `tests/` | Contains unit tests and several hardware/side-effect diagnostics. `test_pipeline.py`, `test_cycle.py`, `test_speak.py`, `diag_microphone.py`, and `diag_tts.py` can access microphone/speaker, invoke app functions, create temporary files, or touch persisted state. They were not run under the prompt’s safety constraint. |
| `data/`, `memory.json`, `assets/`, `hand_landmarker.task`, `.venv/`, `OllamaModels/` | User/application state, model and runtime assets. Data and memory contents were not read for privacy; database file presence/content and model files were not modified. |

No circular import was confirmed from the lazy module export design and static import tracing. Native DLL loading and actual import success were deliberately not tested because Windows had previously shown a Bad Image/security warning.

## 5. Confirmed findings

### F1 — Chat transcript is coupled to successful TTS synthesis (**CONFIRMED, source**)

`vision.py:687` (`stream_conversational_response`) passes the Ollama token stream through `split_stream_into_sentences` and then to `tts_manager.speak_stream`. It uses the returned `full_reply` for `set_vision_state(..., result=full_reply)` and the interface displays `result` in its conversation overlay. In `modules/tts_stream.py:572–574`, a sentence is queued only when `_synthesize_sentence` returns an audio path. At `:599`, the sentence is added to `accumulated_sentences` only after it is dequeued for playback. Thus synthesis failure, or cancelled audio before dequeue, can discard generated text from the string returned to the HUD even if Ollama generated it. This directly connects “VISION does not speak” and “typed chat shows no answer.”

The Edge-TTS timeout in the current code is **5.0 seconds** (`modules/tts_stream.py:339–340`), not the historical 3.5 seconds. On timeout it falls back to Windows synthesis, but if those paths fail, no audio is queued. No generated-text-only fallback is visible in this pipeline.

### F2 — HUD text uses a fragile single-file mailbox (**CONFIRMED, source; symptom PARTIALLY CONFIRMED**)

`interface.py:788` writes each submission to `data/user_query.json` using a normal `open(..., "w")` plus `json.dump`. The backend’s `vision.py:1822` poller reads the same fixed path and does not delete or acknowledge the request. A crash/interleaved read can see a partial JSON document; the outer handler at the end of `user_query_poller` silently catches all exceptions. There is no retry/acknowledgement/status per query. The file stores one request, so rapid submissions overwrite earlier requests. A leftover request may also be processed after a backend restart because `_last_user_query_id` resets to `None` and the mailbox file remains.

On detection, the poller at approximately `vision.py:1850–1855` creates a new daemon thread for every text command. `process_command()` has no global serialization lock (`vision.py:1750`), but the singleton TTS manager, cancellation event, mixer, and state JSON are shared. Multiple submissions can race and overwrite each other’s state or interrupt/cross-contaminate speech.

`submit_text_input` clears the input and optimistically appends the user line before knowing whether the backend received it. It does not display an error/acknowledgement if the mailbox write fails. In the HUD, Enter and SEND both call this method (`interface.py` around 1171 and 1431), so both paths exist. Source inspection therefore does **not** support the claim that SEND/ENTER is entirely unwired; it supports a fragile end-to-end transport and response path.

### F3 — Ollama is unavailable at the audit runtime snapshot (**CONFIRMED, runtime observation; lasting cause UNCONFIRMED**)

A read-only GET to `http://127.0.0.1:11434/api/tags` timed out within two seconds on 25 November 2026. This agrees with backend behavior: `is_ollama_service_running()` checks `/api/tags` (`vision.py:640` vicinity), and `get_installed_ollama_models()` returns an empty list on API errors (`:656–666`). It does not establish whether Ollama is installed, whether it failed to start, or whether a firewall/host setting is involved. No attempt was made to start Ollama or run inference.

Chat calls `start_ollama_service()` if the API is unavailable, but if the service cannot be started, it still continues to query models and eventually speaks the “no models installed” message. Given F1, if TTS is also unavailable this error message may also be invisible in the HUD. The repo’s `vision_config.json` selects `llama3.2:1b`; no model pull is triggered by code.

### F4 — faster-whisper cannot run in this current venv and will not retry after failure (**CONFIRMED, environment/source**)

The project venv is Python **3.13.7**. Installed package metadata: SpeechRecognition 3.17.0, PyAudio 0.2.14, NumPy 2.5.4, Ollama 0.6.3, edge-tts 7.3.1, MediaPipe 1.2.2, pygame 2.6.1, psutil 7.2.2, and opencv-python 5.0.0.93. `faster-whisper` and `av` are **not installed**. These are metadata checks only; they do not validate native imports or compatibility.

`modules/stt.py:109` starts async Whisper initialization. On failure, `_whisper_failed = True`; the entry guard at the same function returns whenever it is true, so no retry can occur during the process. `requirements.txt` and `requirements-windows.txt` do not list faster-whisper, so a clean environment cannot activate the advertised local Whisper route. Google recognition is the actual fallback and requires internet access.

### F5 — SAPI STT fallback is a stub and not in the active fallback chain (**CONFIRMED, source**)

`modules/stt.py:194` imports `win32com.client` and then immediately returns an empty string. `transcribe_audio()` at `:205` tries Whisper and Google only; it never calls the SAPI function. Comments/documentation claiming an active SAPI recognition fallback are inaccurate. This is a weakness in offline voice recognition, not a cause of typed chat failure.

### F6 — Memory clearing leaves SQLite records intact (**CONFIRMED, source**)

Persistent user memories are stored in `data/vision_memory.db` by `modules/memory_db.py`; the `save_memory()` upsert on unique `(category,key)` does support updating a record. `modules/chat.py` calls `build_memory_context_prompt()` and injects the SQLite memories into the system prompt. However, `vision.py`’s `clear_memory` branch (`:1617`) calls only the legacy JSON `save_memory({...})`. It does not call `db_delete_memory`, so the “Memory cleared” confirmation is false for SQLite records and those records continue to be injected into later chat prompts.

`add_note` appends to the JSON list (`vision.py:1560` vicinity) without duplicate detection or correction/update. `save_preference` writes to a single fixed key (`preference/user_preference`), so it updates the prior preference by upsert, but the DB return value is ignored and success is announced even if persistence fails. This means updates work for that one fixed preference slot but not as a general memory-edit mechanism.

The SQLite `conversation_turns` table and `get_recent_turns()` exist, but `prepare_chat_messages()` does not query them. Chat context is primarily `ConversationContext` in RAM, with legacy JSON `last_conversation` used only if the active context is empty. Therefore persistent conversation turns in SQLite are recorded but not restored into normal follow-up context.

### F7 — Web “search” opens a browser; it does not research or return citations (**CONFIRMED, source**)

`modules/router.py` routes “search”/“look up” requests to intent `search`. `modules/browser.py:79` (`search_web`) URL-encodes the query and calls `webbrowser.open()` for Google or YouTube, then returns a status string. It neither fetches result pages nor returns evidence to `vision.py` for summarization. This is normal browser search behavior but does not satisfy in-app current-information/research with source citations. Typed search can appear to do nothing in the HUD if the browser did not open or the returned status was spoken but F1/TTS prevents the result from being displayed.

### F8 — Camera-only fallback does not publish a camera frame (**CONFIRMED, source; hardware symptom not reproduced**)

The current local `HandTracker._worker_loop()` continues camera capture when MediaPipe is unavailable/restricted. In the fallback branch (`modules/hand_tracking.py:316` vicinity), it updates `tracking_status` and `hands_count` but not `preview_frame`. `interface.py` draws the PIP only when `telemetry.preview_frame is not None`. Therefore if the camera opens but MediaPipe cannot initialize (including a blocked/incompatible DLL), the webcam preview remains absent even though the camera worker is alive. Hand detection itself correctly cannot proceed in this fallback.

The original prior audit notes about `cv2.pyd`/`libmediapipe.dll` and Smart App Control are **UNCONFIRMED for this machine today**. The current code attempts a guarded DLL load and logs an error; it must not be mistaken for evidence that the native dependency is working. No native import or camera test was run.

### F9 — Audio capture can be initialized concurrently (**PARTIALLY CONFIRMED; crash root cause UNCONFIRMED**)

The current uncommitted changes introduce a process-wide PyAudio singleton (`modules/stt.py`) and have `ClapDetector` use it. This addresses repeated PyAudio object construction inside one process. However, `start_vision()` starts microphone calibration and the wake-word listener in separate daemon threads while starting the clap detector. Calibration and `safe_listen()` acquire `vision.py`’s `audio_lock`; the clap detector does not use that lock and owns a live PyAudio input stream. In standby, clap monitoring and wake listening may capture concurrently. During active listening the clap stream is paused with `stop_stream()` but remains open until resume/stop. The shared PyAudio singleton does not serialize separate streams.

This is a plausible source of device contention and native instability, but the reported `0xC0000005` cannot be attributed to it without a crash dump, Windows Event Viewer/module evidence, or reproducible isolated tests. No access violation was observed during this audit.

### F10 — TTS cleanup may still silently fail; historical WinError 32 is not reproduced (**PARTIALLY CONFIRMED**)

The current playback path calls `pygame.mixer.music.unload()` in `finally` (`modules/tts_stream.py:488–519` vicinity), which is the right kind of release step before deleting a file. The cleanup helpers at `:289` and `:302` still catch deletion errors and discard them. The PowerShell fallback’s `MediaPlayer` object is not explicitly closed/disposed in its script, though its process exits after playback. Those paths can mask a lingering lock and leave temporary audio files behind, but no WinError 32 was observed. Edge-TTS timeout is now 5 seconds, not 3.5. Current pyttsx3 is not the primary path in this TTS module; the code uses Edge-TTS and direct Windows synthesis helpers.

## 6. Partially confirmed and unconfirmed reports

| Historical/current claim | Status | Evidence and limit |
|---|---|---|
| Microphone does not activate / MIC STANDBY | **PARTIALLY CONFIRMED** | Source has wake/clap/active paths; current runtime device capture was not attempted. UI standby label is a state display, not proof a listener is absent. Shared-stream concurrency is plausible. |
| TALK button fails | **PARTIALLY CONFIRMED** | Button writes activation action; poller sets activation event. Whether main loop is waiting for that event in the current state, and whether the voice stream opens, requires live end-to-end run. |
| Text SEND/ENTER is unwired | **NOT SUPPORTED by source** | Both handlers call `submit_text_input`; file mailbox and UI-to-backend route exist. Transport/result path has concrete weaknesses F1/F2. |
| TTS “does not speak” | **PARTIALLY CONFIRMED** | TTS has synthesis and playback fallbacks but errors can lead to no queued audio and are often swallowed. Speaker device and actual playback unavailable to static audit. |
| Ollama connection refused | **PARTIALLY CONFIRMED** | Current API timed out; this is not a refused-connection result and no Ollama process was observed. Install/server cause unknown. |
| faster-whisper broken due to `av` version 19.0.2 | **UNCONFIRMED / outdated for this venv** | Neither faster-whisper nor av is installed now. No import attempt was made. |
| SAPI fallback always returns empty | **CONFIRMED, source** | Function explicitly returns empty; moreover it is not called. |
| PyAudio/PortAudio caused native access violation | **UNCONFIRMED** | There is a plausible concurrent capture issue, but no native crash evidence/dump. |
| WinError 32 during temp audio deletion | **PARTIALLY CONFIRMED** | Cleanup errors are swallowed; current pygame path unloads first. No actual lock error observed. |
| MediaPipe Smart App Control/DLL block | **UNCONFIRMED today** | Code has defensive probe; no native import/camera test or Code Integrity log access was performed. |

## 7. Complete typed chat failure analysis

### Source path

1. User clicks the input bar, types via `cv2.waitKey`, and hits Enter or SEND in `interface.py`.
2. Both submit handlers call `submit_text_input()` (mouse handler and Enter handling around lines 1171 and 1431).
3. `submit_text_input()` strips the string and writes `data/user_query.json` with an ID, text, method, and timestamp (`interface.py:788`). It immediately appends “YOU” to local HUD history and clears the field.
4. Backend `user_query_poller()` loops every 80 ms, reads the file, compares `query_id` to `_last_user_query_id`, and starts a daemon `process_command(qtext, "text")` thread (`vision.py:1822` onward).
5. `process_command()` writes a `processing` state, saves the user turn in SQLite, routes deterministically, and falls back to `chat` (`vision.py:1750` onward).
6. `stream_conversational_response()` checks/starts Ollama, verifies installed models, builds chat messages, streams tokens, and gives them to TTS sentence splitting (`vision.py:687` onward).
7. TTS synthesis and playback produce `full_reply`; backend stores it in `result` and the HUD later appends it to visible history.

### Failure points, in likely diagnostic order

1. **Ollama unavailability:** confirmed by the local API timeout. A typed ordinary question cannot produce an Ollama answer until the service/model path works. The backend may attempt service startup, but no startup or generation was run to see whether it recovers.
2. **TTS suppresses the text result:** F1. A successful Ollama generation can still fail to return visible text if no audio file is synthesized/queued.
3. **Mailbox write/read races:** F2. JSON writes are non-atomic; polling is faster than 100 ms, so a read can interleave with write. Exceptions in poller are silent. Requests have no acknowledgement, queue, or backend liveness signal.
4. **Shared request processing:** each request gets its own thread but `process_command`, state JSON, chat context, TTS manager, and cancellation event are shared; requests can race.
5. **UI history is optimistic:** input display is not evidence of backend receipt. A missing VISION reply does not distinguish a mailbox failure, Ollama failure, or TTS failure.

The source confirms multiple breakpoints but does not identify which one caused the user's exact current failure. A safe verification test should first stub/fake the Ollama generator and TTS layer, then verify mailbox delivery and state result without touching microphone/speaker or persistent memory. A live integration test should only follow approval and record per-stage IDs/status.

## 8. Complete web-search failure analysis

The typed or spoken text reaches the same deterministic router. Search intent is recognized by common “search” or “look up” phrases; `execute_intent()` calls `search_web()`. The browser module only opens a Google/YouTube URL and returns “Searching Google for …”. There is no HTTP retrieval, parser, summarizer, citation extractor, or result list. Therefore:

- If the expectation is that a browser tab opens, that is implemented but was not run.
- If the expectation is that an answer appears inside VISION with source citations, that capability is not implemented.
- The current Ollama failure is not the primary blocker for simply opening Google. The only necessary result is a local browser launch and UI status response; TTS coupling could still hide that status.

## 9. Complete microphone and native-crash analysis

### Current architecture

- `modules/stt.py` defines one lazy global `PyAudio` instance and a `PersistentMicrophone` that closes the stream but deliberately does not terminate PyAudio.
- `modules/clap.py` uses that shared object, opens a persistent 44.1 kHz mono stream and reads chunks. `pause()` stops but does not close it; `resume()` restarts the same stream.
- `vision.py` has an `RLock`; calibration and most `safe_listen()` capture paths use it.
- `start_vision()` starts calibration, wake-word listener, and clap listener on separate threads. The clap stream is outside the `audio_lock`, so the lock does not enforce a single capture stream.
- In wake/standby, the wake listener captures while clap detection is running. In active mode, clap detection is paused but its stream remains open while a separate microphone object opens.
- During TTS, a voice monitor tries to acquire the lock non-blockingly; it can skip capture when another listener owns the lock. This reduces some overlap but does not coordinate clap capture.

### What this establishes

Concurrent audio-device streams remain possible despite the shared PyAudio object. This can cause device-open failures or platform-dependent contention. It is a credible root-cause candidate for unreliable voice activation, and merits isolated testing. It does **not** prove a native access violation cause. The runtime check in this audit did not open any audio device; the crash code/module and faulting thread are unknown.

`vision.py:get_microphone()` tries the configured device index and falls back to default only if constructing the object fails. An invalid index often fails when the microphone context opens, not when the Python object is constructed; that failure is not retried against the system default in this helper. This makes a stale configured device index a possible failure path. Current config is `null` for the microphone index, so that specific override is not active in this workspace.

## 10. TTS and WinError 32 analysis

- Edge-TTS synthesis runs under `asyncio.wait_for(..., timeout=5.0)`; this disproves the historical 3.5-second claim for the current local code.
- Failure of Edge-TTS falls back to `synthesize_sapi_direct()` then `synthesize_offline_windows()`; both are platform-dependent.
- Pygame playback stops on cancellation and calls `pygame.mixer.music.unload()` in `finally`. This is intended to release the asset before caller cleanup.
- When pygame fails, PowerShell MediaPlayer is launched and polled until exit. The player is not explicitly disposed in the PowerShell body, which deserves a lock/cleanup test.
- `_cleanup_temp_file()` removes the path from its tracking list before trying `os.remove`, then silently suppresses any failure. This loses retry visibility and makes leftover-file diagnosis difficult.
- `speak_stream()` appends text only for queued audio, leading to F1.
- The TTS manager creates one global `audio_lock` if provided, and vision passes the application lock. The older claim that it always maintains an independent lock is no longer true in the current source; the manager accepts an injected lock and receives `vision.audio_lock`.
- Current `modules/tts_stream.py` no longer uses pyttsx3 as the primary fallback. The configured `tts_engine` value does not select the visible synthesis path in the inspected code.

No speaker playback or deletion was attempted; WinError 32 remains a hypothesis based on cleanup design, not an observed current failure.

## 11. Memory storage, retrieval and update analysis

### Storage

- SQLite: `data/vision_memory.db`, tables `memories` and `conversation_turns`; initialized when `modules.memory_db` imports.
- Legacy JSON: `data/memory.json` is selected by config-relative `DATA_DIR`; root `memory.json` also exists in the project and may be legacy/user data. No content was read.
- `save_memory(category,key,value)` uses a SQLite upsert on `(category,key)`, so the same key updates rather than duplicates.
- The SQLite conversation table records user and assistant turns via `db_append_turn` from `process_command`.
- JSON stores name, notes, and the last ten conversations. Note appends do not deduplicate.

### Retrieval

- Name and preference intents read SQLite directly.
- The chat prompt reads legacy JSON `name`/`notes` and appends every SQLite permanent memory using `build_memory_context_prompt()`.
- SQLite conversation history is not incorporated into prompt building; only active in-memory `ConversationContext` and, when empty, JSON `last_conversation` are used.
- All stored SQLite memories are injected on every prompt, not selectively retrieved by relevance. This can grow prompts over time and includes facts unrelated to a query.

### Updates/clears

- User name and the single preference key are upserted and therefore replace earlier values.
- General notes are JSON append-only; there is no update/deduplication path for note identity.
- Clear memory clears JSON but not SQLite; confirmed bug F6.
- Forget-memory for generic text searches only the first matching SQLite result and can leave matching legacy JSON note/name data, depending on branch.
- The DB helper blocks sensitive-looking substrings, but it ignores `save_memory()` return values in the command layer in some paths, so the assistant can claim it remembered a value that was rejected or not persisted.
- Persistent conversation history does not imply active persistent conversational context; those are currently separate behaviors.

No memory data was altered and no memory-writing command was run.

## 12. Ollama integration analysis

- Configured endpoint: `http://127.0.0.1:11434`; model: `llama3.2:1b`.
- Service detection requests `/api/tags`; executable lookup searches PATH, common Windows locations, and project-local candidates.
- Startup launches `ollama serve` only if endpoint is not reachable, then polls for up to about eight seconds. The code does not retain the process handle or verify ownership, which complicates lifecycle cleanup.
- Model verification first requests `/api/tags`, chooses an existing compatible name, and does not pull/download a model. If no model is listed, it reports a pull command.
- The HTTP tags helper turns every exception into an empty list, obscuring differences between no model, refused connection, timeout, and malformed response in later routing.
- `modules/chat.py:stream_ollama_tokens()` uses `ollama.chat(stream=True)` and catches API exceptions, yielding user-facing text for some errors. This generator still enters the TTS-bound path.
- Live check: API endpoint timed out. No inference, service startup, model listing, or model pull was performed.

## 13. Computer vision and hand tracking analysis

- `HandTracker` runs in a background worker and searches camera indices/backends in `open_camera()`.
- It loads MediaPipe Tasks only if available, probes `libmediapipe.dll`, and sets status to camera active when detector initialization fails.
- With detector absent, it continues capturing but does not assign the latest camera frame to `preview_frame` (F8); therefore PIP visibility does not prove camera access in fallback mode.
- Hand results update landmarks, gesture, and preview telemetry. The interface consumes this telemetry and draws PIP if a frame exists.
- The camera worker, DLL loader, and physical camera were not invoked/tested in this audit. Code Integrity logs, exact native crash module and privacy permission were unavailable.
- The native DLL preflight does not establish that Windows security caused the problem, and must not be described as a security bypass. No security protections were disabled.

## 14. Launcher and process analysis

- `run_vision.bat` derives `PROJECT_DIR` from `%~dp0`, changes directory, activates `.venv`, runs a Python import-based Ollama check, optionally calls `start_ollama_service()`, then starts `vision.py`.
- The preflight command imports all of `vision.py`, which imports native/audio modules and constructs the global TTS manager (pygame mixer initialization). This adds heavyweight initialization and import side effects to what is intended to be a simple Ollama check. It occurs in a separate short-lived Python process before the actual app process.
- `run_vision_portable.bat` derives root dynamically and optionally sets `OLLAMA_MODELS` for the current launch session, which is preferable to a permanent global setting. It creates a portable model directory and prompts interactively.
- `run_vision_silent.vbs` first resolves `.venv` relative to itself, but then checks `%USERPROFILE%\Downloads\Vision\.venv\Scripts\pythonw.exe`, a machine-specific fallback that is incorrect for arbitrary USB installations. Its final generic fallback uses `pythonw.exe` from PATH.
- The app uses `modules/instance_lock.py` to reject a second backend instance. UI launch checks `interface_proc`; no comprehensive process tree supervisor was identified. Exit cleanup calls `shutdown_app()` and terminates/kills the interface child.
- Launchers were not executed to avoid starting/stopping Vision or changing process state.

## 15. Dependency and compatibility analysis

Current `.venv` metadata was read without importing native libraries. It is Python 3.13.7 with recent major versions of NumPy and OpenCV; `mediapipe` is listed as 1.2.2. Requirements use open lower bounds and no upper bounds, and omit faster-whisper. This permits future installs to select materially different major versions and means a clean install does not include the optional offline recognizer.

This metadata is **not proof** of ABI incompatibility. Native import and camera/audio access tests were avoided because the user reports Windows Code Integrity/Bad Image incidents. For diagnosis, collect the exact Python executable, architecture, installed wheel metadata, import traceback, Windows Event Viewer/Application Error details, and Code Integrity event for the faulting module. Do not download replacement DLL/PYD files or disable protections.

## 16. Why previous debugging may not have closed the issue

1. Tests that invoke `_synthesize_sentence()` or `vision.speak()` test audio generation/output, but do not prove that Ollama-generated text is still returned when speech synthesis fails. The current architecture couples those channels.
2. A “microphone opens” test does not prove wake-word and clap streams can coexist with calibration and active capture; the current shared PyAudio object does not serialize all streams.
3. A router test for `search` only proves a browser URL can be created, not that in-app web research/results/citations exist.
4. A memory save test does not test restart retrieval, updates, JSON/SQLite consistency, or the `clear_memory` route.
5. The unacknowledged single-file mailbox makes it hard to tell whether a typed query reached the backend; poller errors disappear silently.
6. Test scripts named `test_pipeline.py`, `test_cycle.py`, or `test_speak.py` exercise hardware, TTS, app routing, and persisted state. Their success output is not isolated evidence unless each stage records actual assertions and relevant runtime environment.
7. Hardware/native problems cannot be resolved by syntax/unit tests alone. No recent output from the user's actual microphone, speaker, camera, or Windows Code Integrity logs was present in the workspace.

## 17. Safe repair order recommended

1. **Establish observability without changing the UX:** per-request query ID; log/visible error for file decode, backend receipt, route, Ollama start/model check, first token, TTS synthesis/playback, and response commit. Do not log private audio or full sensitive memory.
2. **Decouple text from speech:** collect generated text independently of TTS, publish it to HUD regardless of playback success, and report TTS errors separately. This should be the first functional change because it addresses typed and spoken chat visibility while preserving existing voice output.
3. **Replace or harden the mailbox:** atomic temp-write/replace and a small queue or request/response files keyed by ID; acknowledge receipt/completion; serialize commands or protect the singleton TTS/chat state. This is an integration reliability repair, not a UI redesign.
4. **Verify Ollama standalone:** use the same endpoint/model config outside the app; distinguish service unavailable, no model, and inference failure. Do not pull models without the user's explicit choice about disk/network usage.
5. **Stabilize microphone ownership:** choose one capture coordinator or explicitly arbitrate clap/wake/active/TTS monitoring streams; retry invalid configured device index with default on open failure; ensure pausing/releasing semantics are deterministic. Reproduce in a small diagnostic before changing PyAudio architecture.
6. **Repair memory consistency:** decide whether SQLite is canonical; make clear/forget/update operations cover the intended records across stores; test fixed-key preference update, note de-duplication/correction, restart retrieval, and truthful persistence confirmations.
7. **Define expected search behavior:** either accurately label current feature as “open a browser search” or, if in-app answers/citations are desired, design a separate retrieval layer with explicit providers and source handling.
8. **Address hand-tracker fallback preview and cleanup:** publish camera frames when MediaPipe is unavailable; separately validate native import and camera access under current Windows protections.
9. **Pin/test dependency ranges only after collecting native evidence:** constrain Python/package matrix in a separate change, with a reproducible environment and fresh-venv test.
10. **Then run full integration tests** in a controlled session with explicit hardware/model access and clean, backed-up test data.

## 18. Verification plan for the next repair stage

| Area | Safe first verification | Full verification (requires live resources) |
|---|---|---|
| Typed transport | Unit test atomic dispatch/poller with a temporary directory and fake command handler; test malformed/rapid/stale mailbox cases | Type “Hello Vision”; verify backend receipt, Ollama text, visible result with TTS disabled |
| Text/TTS separation | Fake token stream and force synthesis failure; assert HUD result still contains full generated text and error state reports TTS failure | Live Ollama chat with output device and synthesis online/offline |
| Ollama | GET `/api/tags`, verify process and model list, separately call configured model | Full chat and stop/cancel test; no model pull unless approved |
| Search | Mock `webbrowser.open`; assert URL/query and UI status | Confirm default browser launches; for in-app research separately verify fetched source URLs and dates |
| STT | Mock Whisper loader failure/retry and recognition fallback; test invalid configured index fallback | Device enumeration and short capture, then wake phrase and command transcription in user's environment |
| Audio concurrency | Unit/instrumentation test proving only one stream owner at a time | Exercise standby clap+wake, TALK, response barge-in, return to wake listening; capture logs and Windows fault report |
| TTS files | Fake pygame/player and assert unload/close precedes deletion; test cleanup retry/reporting | Generate and play Edge and offline WAV; inspect temp directory after normal completion/interruption |
| Memory | Use isolated temporary SQLite + JSON stores for update, duplicate note, clear, forget, and restart tests | User-approved sample memory commands and restart; inspect results without dumping private contents |
| Hand tracking | Fake camera and MediaPipe results; assert preview frame updated even when detector unavailable | Real webcam preview, hand detection and gestures; verify cleanup and Windows security logs if DLL load fails |
| Launchers | Static path checks and mocked subprocess | Launch/stop from local and changed USB drive letter in a safe test copy |

## 19. Risks of repairs

- Replacing the file mailbox can affect existing HUD/backend compatibility; use the existing JSON schema or a versioned migration.
- Adding command serialization improves correctness but may make later requests wait behind long model calls; cancellation semantics must be explicit.
- Decoupling TTS and text result needs care so partial streamed output, cancellation, and the current speaking-state HUD remain coherent.
- Changing mic stream ownership can alter clap detection sensitivity and wake latency; do not close shared PyAudio globally while a stream/thread still uses it.
- Consolidating memory into SQLite risks losing legacy JSON notes if migration/backup is omitted; never clear either store until a tested migration is approved.
- Dependency pin changes can affect Windows wheel availability, GPU/native behavior, and portability; validate in a separate environment before replacing `.venv`.
- Search retrieval introduces network/privacy behavior and source attribution requirements; it should remain distinct from merely opening a browser.
- A preview fallback may raise CPU usage if it copies every frame; keep latest-frame-only behavior and render-rate sampling.

## 20. Audit actions and runtime limitations

- Read the supplied investigation prompt, local source tree, launchers, requirements, config structure, test scripts, and relevant current Git diffs/history.
- Confirmed local `.venv` package metadata and Python version without importing native OpenCV, MediaPipe, or PyAudio extensions.
- Made one read-only request to the local Ollama tags endpoint; it timed out. Did not start Ollama or invoke a model.
- Did not run tests because the available “pipeline”/diagnostic tests can access real audio devices, speak, touch persistent state, launch applications, or alter runtime state. The strict investigation instructions say to ask before such potentially disruptive tests; no such approval was available.
- Did not access camera/microphone/speaker, inspect Windows security logs, modify any source/config/data, install dependencies, or start the app.

## 21. Requested review / approval boundary

This document is an investigation report only. No repair is started here. The safest next step is for you to give this report to ChatGPT/Antigravity for independent review, then approve one small repair stage—recommended first: **separate generated text from TTS output and add request-level HUD status/diagnostics**. After that, repair the shared-file transport and audio ownership using isolated tests. No model download, dependency change, or memory migration is recommended without a separate explicit decision.
