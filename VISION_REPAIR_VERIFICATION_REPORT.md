# VISION — Critical Repair Verification Report

**Audit date:** 2026-12-07  
**Mode:** Independent, read-only verification  
**Verdict:** **PARTIALLY REPAIRED; NOT READY FOR DAILY USE**

## Summary

Several material repairs are present in the current source. The planner now classifies common failure strings and structured results, avoids retrying actions outside a read-only intent allowlist, and reports exceptions from side-effecting actions as uncertain. The security policy now denies unknown intent names and contains argument checks. The Windows mutex implementation fixes the original `GetLastError` retrieval issue, and the stop script now scopes process matching to this project path.

The repair is incomplete. The current `run_vision_silent.vbs` contradicts the repair report: it has no `WriteLog`, no error logging, does not forward `--background`, and falls back to system `pythonw.exe` if the project interpreter is missing. The newly added critical-repair test fails on precisely this mismatch. The mutex still fails open if its Windows API setup raises. Planner status classification is heuristic for text responses, and task confirmation/resume can lose the result of the confirmed action. The capability policy is a useful improvement, but URL and path validation are not comprehensive and are enforced at command entry points rather than at the side-effect helpers themselves.

## Overall repair status

| Original critical/high finding | Classification | Evidence |
|---|---|---|
| Planner marks explicit error text completed | **PARTIALLY FIXED** | `classify_executor_outcome()` recognizes common errors and structured `{ok: false}` results. It still infers success from most nonempty strings; real `execute_intent()` generally returns user-facing strings, so correctness depends on message wording. |
| Automatic retry can duplicate side effects | **FIXED AND VERIFIED** | Retry is limited to `IDEMPOTENT_READ_ONLY_INTENTS`; exception from `create_folder` is classified uncertain and not retried in `test_critical_repairs.py`. Independent focused suite reached and passed these assertions. |
| Cancellation and recovery | **PARTIALLY FIXED** | Cancellation is checked before/after an executor call and between steps. It cannot interrupt a currently executing synchronous operation. Task state is still in memory and does not survive restart. Pause/cancel races within the last step are not covered. |
| Confirmation handling / resume | **PARTIALLY FIXED** | Planner advances `current_index` past a `paused_for_confirmation` step before requesting confirmation. It does not receive or store the actual confirmed operation’s outcome. On resume it skips that step; a denied, failed, or uncertain send can therefore be followed by a completed task result. Tests do not exercise real confirmation, denial, execution failure, then resume. |
| Deny-by-default and unknown-intent rejection | **FIXED AND VERIFIED** | `CAPABILITY_POLICY` is explicit and `check_permission()` denies empty/unregistered intent names. Focused security assertions passed. |
| Argument validation | **PARTIALLY FIXED** | Checks exist for selected app, folder, URL, volume, email recipient and chess arguments. Many other intent argument schemas and value bounds have no validation. The regression suite checks a small set of representative cases only. |
| Path traversal/protected paths | **PARTIALLY FIXED** | Literal `..` and some Windows system roots are rejected. Validation does not canonicalize every Windows namespace form or resolve junctions/symlinks, nor constrain paths to an explicit permitted root. `startswith` is not a component-aware boundary check. |
| Dangerous URL and shell input | **PARTIALLY FIXED** | A broad shell-pattern regex and metacharacter check exist; `javascript:`, `data:`, `vbscript:`, `file:` and other listed schemes are blocked. The `open_site` validator does not parse/validate host and scheme with a strict URL policy; arbitrary HTTP(S) hosts remain allowed. Regex filtering cannot establish safety for every shell spelling or downstream pathway. |
| All execution pathways enforce permissions | **PARTIALLY FIXED** | `process_command()` checks routed intents and `TaskPlanner.execute_plan()` checks each planned step. The destructive helpers and `execute_intent()` do not enforce the capability check themselves, so safety relies on all callers continuing to route through these two gates. Confirmation fulfillment dispatches actions from stored pending state without a fresh permission/argument check. |
| Arbitrary LLM-generated command bypass | **FIXED AND VERIFIED WITH LIMITS** | There is no generic shell executor in the reviewed command routing; unknown model/router intent names are denied by the policy. The dangerous-shell tests passed. This does not prove every future helper or direct module caller is gated. |
| Windows mutex API and cross-process behavior | **FIXED BUT INSUFFICIENTLY TESTED** | `WinDLL(..., use_last_error=True)`, `CreateMutexW`, and `ctypes.get_last_error()` are used. The independent critical test’s child-process mutex check passed; Phase 7’s same-process duplicate/release check also passed. However, the broad exception handler returns `True`, allowing startup if mutex setup fails. Full application double-launch was not repeated. |
| Silent launcher logging and interpreter selection | **NEW REGRESSION** | Current `run_vision_silent.vbs` is a 20-line fallback launcher without the claimed `WriteLog` or `Err.Number` handling and without argument forwarding. It falls back to PATH `pythonw.exe`. `tests/test_critical_repairs.py` fails its own `WriteLog`/`Err.Number` source assertion. File modification time is later than the launcher log entries. |
| Correct working directory / project shortcut | **FIXED BUT INSUFFICIENTLY TESTED** | Read-only inspection of the actual Desktop `.lnk` confirms `wscript.exe`, the project VBS path, and project working directory. Historical logs show starts using the project `.venv\Scripts\pythonw.exe` and a second instance message on 2026-12-07 at 20:26. Those logs predate the current VBS contents, so they do not verify the launcher as it exists now. |
| Process-specific shutdown | **FIXED BUT INSUFFICIENTLY TESTED** | Current `stop_vision.bat` requires both the normalized project root and exact `vision.py`/`interface.py` path in the Python command line. The critical test checks this source text only; it does not run the script against Vision and an unrelated Python process. |
| MediaPipe compatibility and real landmarks | **NOT FIXED / UNVERIFIED** | The prior audit’s webcam test failed at camera acquisition before reaching synthetic tests. Repair report also lists the MediaPipe workaround as unverified. No camera or actual landmarks were tested in this pass. |
| Offline neural STT | **NOT FIXED** | Repair report says `faster-whisper` remains blocked by the CTranslate2/Smart App Control issue. No change or test resolves it. |
| Live Gmail/Outlook OAuth | **NOT FIXED** | OAuth remains unconfigured and no live mail access was exercised. Mocked API tests are not proof of live operation. |

## Detailed findings

### 1. Planner safety

**Improvements confirmed:** The intent retry allowlist is limited to read-only operations. Non-idempotent exceptions become `uncertain` without a second call. The focused test checks explicit failure text, empty output, uncertainty, a structured error, a side-effect exception called exactly once, a read-only retry, and cancellation between steps. Those assertions passed when the focused suite was independently run.

**Remaining issues:**

- String outcome classification remains heuristic. Most nonempty strings are considered complete unless they match `_FAILURE_TEXT_RE` or `_UNCERTAIN_TEXT_RE`. Since actual command handlers commonly return prose rather than structured outcomes, an unrecognized failure phrase can still be marked complete.
- Multi-step splitting and intent resolution remain natural-language heuristics, not a validated plan representation. Unsupported or misparsed clauses are not comprehensively tested.
- On a confirmation-required step, `current_index` is incremented before the confirmation action is fulfilled. The later confirmation handler runs outside the planner and does not feed its actual result back into the `TaskRun`. A later resume skips the pending step. The task can then report completion despite a canceled/failed/uncertain operation.
- `cancel_active()` cannot abort an external action that is already running synchronously. It can prevent later steps after control returns.
- Task state is explicitly in-memory only; restart recovery remains absent.

### 2. Security

The capability registry is a meaningful improvement over allow-by-default behavior, and the focused unknown-intent, malformed-argument, dangerous-text, and confirmation assertions passed. However, `check_permission()` validates only a subset of arguments. Path validation checks literal `..` and configured system prefixes; it is not a complete canonical-path or allowed-root policy. URL validation rejects selected schemes and shell-like characters but accepts any remaining nonempty site string at this layer. `modules.browser.sanitize_url()` is stronger on scheme/netloc, but it is not the only URL path in the project and the policy itself does not use it.

In the reviewed source, the primary direct entry is `process_command()`, and planned steps use `check_permission()` inside the planner. Side-effect helpers are not intrinsically protected; future/direct callers could bypass the central check. Confirmation dispatch uses previously staged data and a user “yes”, but does not revalidate the intent or arguments at execution time. No generic LLM-provided shell command executor was found in the command routing inspected; that is a positive finding, not proof that every helper call is guarded.

### 3. Windows deployment

The actual Desktop shortcut was inspected without launching it:

- Target: `C:\Windows\System32\wscript.exe`
- Arguments: the project `run_vision_silent.vbs`
- Working directory: `C:\Users\syeda\OneDrive\Documents\Desktop\Vision`

Historical `launcher.log` / `vision.log` entries at 20:26 show the project venv interpreter starting and a second-instance message. These entries support that an earlier launcher version ran. But `run_vision_silent.vbs` was modified at 20:33 and its current content has no logging, does not forward `WScript.Arguments`, and falls back to PATH `pythonw.exe`. Therefore the current silent-launch repair is not in the working source.

There is a second background-mode issue: `start_vision()` checks `--background`/`--standby`, but `main()` calls `open_interface()` unconditionally before `start_vision()`. Even if an argument reached Python, the unconditional call opens the HUD first, so background mode is not reliably silent. The current VBS does not pass the argument at all.

The mutex fix correctly obtains the Windows last-error value in normal operation, but exception handling is fail-open (`return True`). If the Win32 mutex call fails due to an API/configuration problem, duplicate instances can still start.

`stop_vision.bat` now scopes the process command line to the project root. The check is better than matching any `vision.py`, but the independent test only inspects the batch file text; a positive and negative process-control test is still needed.

### 4. Nine reported test suites

The critical repair report claims all nine suites ran. I inspected all nine test files named there. They cover a mixture of simulation, isolated temp data, mocked services, and hardware/Windows actions. A claim in the repair report is not equivalent to a rerun or proof of coverage.

| Reported suite | What its test actually covers | Independent run in this audit |
|---|---|---|
| `test_critical_repairs.py` | Simulated planner/security, child-process mutex check, then source-text assertions for stop script and VBS logging. | **Ran; failed.** Planner/security assertions and cross-process mutex reached/passed; failed because current VBS lacks `WriteLog` and `Err.Number`. |
| `test_phase7_integration.py` | Temp-path logging/redaction, dependency diagnostics, same-process named mutex, isolated startup folder, launcher source checks. | **Passed** (temporary test artifacts cleaned by suite). Does not launch the actual shortcut. |
| `test_phase4_final_stabilization.py` | Fake planner executor; selected cursor/selection/delete/hit-test operations; offscreen render timing; source existence and same-process mutex. | **Passed** at 4.99 ms/frame in this run. It does not test Ctrl+C/X/V, multiline editing or full GUI responsiveness. |
| `test_phase1_chess_and_routing.py` | Chess rule/persistence checks in temporary databases and router behavior. | Not run; the test creates and removes temporary databases. Earlier report claims a pass; not independently confirmed here. |
| `test_phase2_memory.py` | Isolated JSON/SQLite behavior, but calls `backup_memory_stores()` on real stores and reads real memory metadata before the temporary cases. | Not run because it performs a backup write against user stores. |
| `test_phase2_voice_reliability.py` | Synthetic STT/speaker cases plus real microphone capture and temporary audio. | Not run; requires physical microphone capture and can create temporary audio. |
| `test_phase2_windows_automation.py` | Launches/closes Notepad, checks windows, sets volume, and creates a temp folder. | Not run; it changes desktop state and launches/terminates an application. |
| `test_phase3_integrations.py` | Mocked Gmail/Outlook/YouTube API behavior and URL sanitization; also writes/deletes a Windows keyring test secret. | Not run; touching the OS credential store is not appropriate for a strictly read-only audit. Live OAuth is not tested by the default run. |
| `test_phase4_tts.py` | Real SAPI/audio playback and interruption plus temporary audio/data. | Not run; it plays audio and creates files. |

**Independent executions:** `test_critical_repairs.py` (failed at launcher-source assertion), `test_phase4_final_stabilization.py` (passed), and `test_phase7_integration.py` (passed). For tests that append audit events, the test runner routed default audit logging away from project data; the Phase 4 suite’s explicit audit file was confined to its own temporary directory. No source, configuration, dependency, or user data file was edited by this verification.

The critical-repair test is itself incomplete as a Windows deployment test: it checks VBS text and stop-script text, but does not launch the shortcut or run `stop_vision.bat` against both a Vision process and a deliberately unrelated Python process. Phase 4’s “real HUD” test operates on an in-memory OpenCV canvas, not a live GUI window. The TTS suite includes physical audio actions and the voice suite uses a real mic; their reported “passed” status is not evidence from this verification.

## Files inspected

- `VISION_CODEX_INDEPENDENT_AUDIT.md`
- `VISION_CRITICAL_REPAIRS_REPORT.md`
- `modules/task_planner.py`
- `modules/security.py`
- `modules/instance_lock.py`
- `modules/browser.py`
- `modules/files.py`
- `modules/apps.py`
- `vision.py`
- `run_vision_silent.vbs`
- `create_shortcut.ps1`
- `stop_vision.bat`
- All nine test suites listed in the critical repair report
- Actual Desktop `VISION AI.lnk` target, arguments and working directory (read-only COM inspection)
- `data/logs/launcher.log` and `data/logs/vision.log` (timestamps and startup/duplicate-instance lines only)

## Remaining manual tests

1. Launch the current Desktop shortcut and confirm its current VBS source starts the intended `.venv` interpreter, initializes the background microphone, and handles startup errors visibly in logs.
2. Verify background mode does not show the HUD until activation; verify standby/active transitions with real wake phrases and repeated physical double-claps, including noisy conditions and microphone loss.
3. Test the stop script while Vision and an unrelated Python process are both running; confirm only project-owned processes are terminated.
4. Test actual camera access, MediaPipe initialization and nonzero hand landmarks with a visible hand; verify gestures and continuous tracking. The previous webcam suite stopped at camera unavailable.
5. Test live Gmail/Outlook OAuth with configured official credentials. Mocked service responses are not live integration verification.
6. If the claim requires neural offline STT, resolve and test the unavailable `faster-whisper`/`ctranslate2` environment; otherwise document the actual fallback behavior.
7. Exercise confirmation-required multi-step actions end-to-end for confirm success, user denial, provider failure, timeout and resume; make sure task result reflects the actual side effect.

## Final verdict

**PARTIALLY REPAIRED; NOT READY FOR DAILY USE.** The planner’s retry restriction, basic failure classification, deny-by-default unknown intent handling, corrected Win32 last-error retrieval and project-scoped shutdown matching are real improvements. They are not enough to accept the repair as complete: the current launcher has regressed from the implementation described in its report and fails its own new source assertion; background-mode behavior is inconsistent; the mutex fails open on exceptions; permissions and path/URL checks are incomplete at the boundaries; and confirmation outcomes can be lost by planner resume. Webcam landmarks, physical microphone activation and live OAuth remain manual/unverified.
