# VISION — Third Repair Verification

**Audit date:** 2026-12-07  
**Mode:** Independent source and test review; no repairs made  
**Verdict:** **PARTIALLY FIXED; NOT READY FOR FULL PHYSICAL ACCEPTANCE**

## Executive summary

The third repair fixes the WhatsApp intent-name mismatch in the primary command path, adds a monotonic confirmation deadline, improves the startup launchers, captures Windows shutdown command output, and changes unknown text outcomes to uncertain. The root silent launcher and its Python generator match, the actual Desktop shortcut points to that launcher, and there is no registered `VisionAI_Startup.vbs` in the current user Startup folder.

Two important safety gaps remain. First, `execute_intent("confirm_action", {"proceed": True}, ...)` is an alternate confirmation handler that does not check the confirmation deadline or revalidate the pending action. I independently probed it with an expired restart confirmation and a mocked shutdown function: it executed the mocked restart. Second, the text success classifier treats clear negative messages such as “Operation not completed” and “No matching result found” as completed. WhatsApp calls/messages require confirmation through the primary UI route, but their lower-level `execute_whatsapp_call()` and `execute_whatsapp_message()` helpers have no confirmation guard of their own. Confirmed WhatsApp message execution also returns success when it has only opened WhatsApp and populated a draft that still requires Enter.

Windows shutdown now distinguishes command acceptance in its spoken message (“in 30 seconds”), but the planner records a zero exit code as a completed action without observing whether Windows later shuts down/restarts. A command timeout is reported as failure even though the command might have been accepted before the timeout. The report’s focused suite was inspected but not run because it writes the project launcher and app state; reported test passes are therefore not independently confirmed here.

## Findings by area

### 1. WhatsApp routing and security

| Finding | Classification | Evidence |
|---|---|---|
| Canonical routing names | **FIXED AND VERIFIED** | `modules/router.py::match_deterministic_intent()` returns `whatsapp_call`, `whatsapp_message`, and `whatsapp_open_chat`. Those same names appear in `modules/security.py::CAPABILITY_POLICY`, `_validate_intent_args()`, the corresponding `vision.py::execute_intent()` branches, and the confirmation map. |
| Call/message confirmation tier | **FIXED BUT INSUFFICIENTLY TESTED** | Policy marks `whatsapp_call` and `whatsapp_message` as `sensitive_confirmed`; `execute_intent()` prepares a confirmation payload. The third-repair test checks tier and that a message prompt is armed, but does not complete an actual confirmation path for each action. |
| Open-chat permission | **FIXED AND VERIFIED** | `whatsapp_open_chat` is `external_network`, not `sensitive_confirmed`; its argument validator requires a nonempty contact and rejects shell metacharacters. The router branch only opens/navigates to a chat, so this is consistent with not sending/calling. |
| Confirmation revalidation in normal command flow | **FIXED BUT INSUFFICIENTLY TESTED** | `vision.py::process_command()` maps pending call/message action types to canonical intents and calls `check_permission()` again before the helper. Third-repair tests do not exercise the complete call/message approval, denial, stale-data and planner-resume flows. |
| Direct/alternate confirmation bypass | **NOT FIXED** | `vision.py::execute_intent()` has a `confirm_action` branch. `confirm_action` is a registered `control` capability; with `proceed=True`, that branch reads the pending action, clears it and invokes `execute_shutdown()` without deadline or permission revalidation. A read-only in-memory probe set an already-expired restart confirmation, mocked `execute_shutdown`, called `execute_intent("confirm_action", {"proceed": True}, ...)`, and observed the mocked restart execute. This is a real alternate-handler bypass. |
| Direct WhatsApp helper calls | **NOT FIXED** | `modules/whatsapp.py::execute_whatsapp_call()` and `execute_whatsapp_message()` perform the external action flow without checking a confirmation token or calling `check_permission()`. The primary `execute_intent()` path guards them, but direct/alternate callers can bypass it. The call helper opens/focuses WhatsApp and triggers the call shortcut. The message helper opens a deep link with the text populated; it does not itself press Send, but exposes a send-ready action without requiring the confirmation gate. |
| Actual message/call result | **PARTIALLY FIXED** | `execute_whatsapp_message()` returns `True` after opening/populating the message and asks the user to press Enter. The confirmation handler records that as `completed`, although WhatsApp has not confirmed delivery and the user may not have dispatched it. `execute_whatsapp_call()` similarly reports “Initiating” after opening/focusing and triggering a shortcut; it does not verify call connection. |

### 2. Windows startup and launchers

| Finding | Classification | Evidence |
|---|---|---|
| Project silent launcher template synchronization | **FIXED AND VERIFIED** | A read-only AST extraction of `modules/startup.py::generate_silent_launcher_vbs()`’s template matched `run_vision_silent.vbs` line-for-line. The VBS selects only `.venv\Scripts\pythonw.exe` or `.venv\pythonw.exe`; no system `pythonw.exe` fallback remains. It sets working directory, logs startup/errors, and forwards `WScript.Arguments`. |
| Windows Startup-folder template | **FIXED BUT INSUFFICIENTLY TESTED** | `modules/startup.py::enable_startup()` now generates a separate `VisionAI_Startup.vbs` that searches for the project, requires its `.venv` Python, logs, and supplies `--background`. Source inspection shows no old system-Python fallback in this template. The actual Startup-folder file does **not** exist in the current user profile, so the generated script was not available for direct inspection or launch. |
| Stale template overwriting the root launcher | **FIXED AND VERIFIED, WITH A SIDE EFFECT RISK** | `enable_startup()` first calls `generate_silent_launcher_vbs()`, which writes the synchronized root template; its separate Startup VBS uses its own updated content. No outdated template was found in current source. Calling `enable_startup()` does rewrite the project VBS, so it is not a read-only generator and tests that call it mutate a project source file. |
| Batch launcher interpreter | **FIXED BUT INSUFFICIENTLY TESTED** | `run_vision.bat` activates `.venv\Scripts\activate.bat` and then runs `python ...\vision.py`; if activation fails it aborts. If the venv is missing it invokes setup, so it may install dependencies when deliberately run in that condition. It was inspected, not executed. |
| Desktop shortcut target and startup conflict | **FIXED BUT INSUFFICIENTLY TESTED** | Read-only COM inspection found target `wscript.exe`, the project `run_vision_silent.vbs` argument, and the project working directory. The shortcut does not pass `--background`, which is appropriate for the normal desktop HUD route. The Windows logon template uses `--background`. Both share the single-instance mutex: if logon startup owns the mutex, launching the desktop shortcut simply exits as a duplicate; no activation/bring-to-front relay was found. The shortcut and background startup therefore do not provide a way for the shortcut click to surface the existing HUD. This conflict is conditional; no Startup VBS is currently registered. |
| Actual launcher/logon behavior | **FIXED BUT INSUFFICIENTLY TESTED** | No launcher or logon process was started in this audit. The second report’s live claims are not independent evidence for the current files. |

### 3. Confirmation timeout and state

| Finding | Classification | Evidence |
|---|---|---|
| Monotonic deadline creation | **FIXED AND VERIFIED** | `modules/context.py::ConversationContext.set_confirmation()` uses injectable `time.monotonic` by default and stores `armed_at` and `deadline`. |
| Expiration on normal command path | **FIXED BUT INSUFFICIENTLY TESTED** | `process_command()` checks `has_pending_confirmation()`, consumes an expired action, records planner timeout, reports timeout, and returns before routing the command. The third-repair test advances a fake clock from 100 to 125 and then 135 seconds and verifies the patched shutdown function was not called. The focused test was not run in this audit. |
| Deadline boundary | **PARTIALLY FIXED** | Expiration checks `now_m > deadline`, so a confirmation at exact equality is still accepted. The test checks before and well after the deadline but has no exact-boundary assertion. |
| Expired/denied task resume | **FIXED BUT INSUFFICIENTLY TESTED** | `complete_pending_confirmation(status="timeout")` sets the step to timeout, sets cancellation, and clears `paused_task`; `execute_plan()` also refuses to resume while a pending step index remains. The focused test only checks that `paused_task` is `None`; it does not attempt resume using a retained stale `TaskRun` reference. The cancellation event should stop that reference before execution. |
| Confirmation reuse and races | **PARTIALLY FIXED** | The normal “yes”/“no” handler clears pending state before execution, and the expired item is consumed once. `ConversationContext` has no lock/atomic consume operation: deadline check, reading the pending payload and clearing it are separate operations. The alternate `confirm_action` branch bypasses both timeout and revalidation (see WhatsApp/security section), so the one-shot deadline is not enforced across all handlers. |
| Timeout test quality | **PARTIALLY FIXED** | Injectable monotonic time is useful and the test checks a post-deadline “yes” is not executed through `process_command()`. It does not test exact deadline equality, concurrent confirmation/expiry, repeated consume, timeout while idle without a command, or the direct `confirm_action` bypass. |

### 4. Restart and shutdown

| Finding | Classification | Evidence |
|---|---|---|
| Process return code, output, exception and timeout | **FIXED BUT INSUFFICIENTLY TESTED** | `modules/system.py::execute_shutdown()` runs `shutdown /s` or `/r` with captured stdout/stderr and a timeout, returns failure on nonzero status and catches `TimeoutExpired`/other exceptions. The third-repair test mocks nonzero, timeout and zero cases; it was not run here. |
| Command acceptance vs. actual system transition | **PARTIALLY FIXED** | On return code zero the user-facing message says Windows “is restarting/shutting down in 30 seconds,” which correctly describes an accepted scheduled request. The function returns `True`; `vision.py` records the action as `completed` immediately. It does not observe a later shutdown/restart or cancellation of the 30-second request. Task completion therefore means command accepted, not that the system transitioned. |
| Timeout/unknown result | **PARTIALLY FIXED** | `TimeoutExpired` returns `False` with a “timed out” message. The confirmation handler maps every false result to `status="failed"`. If the command was accepted but the parent timed out before observing its exit, the real outcome may be uncertain rather than failed. |
| No automatic retries | **FIXED AND VERIFIED** | Shutdown/restart intents are absent from `IDEMPOTENT_READ_ONLY_INTENTS`; no retry loop applies to confirmation fulfillment. |
| No unrelated process termination | **FIXED BUT INSUFFICIENTLY TESTED** | `execute_shutdown()` invokes the Windows shutdown utility; the Vision stop script separately scopes Python termination to the project path. No actual shutdown or stop process test was run here. |

### 5. Outcome classification

| Finding | Classification | Evidence |
|---|---|---|
| Structured-result precedence | **FIXED AND VERIFIED** | `classify_executor_outcome()` handles structured `status`/`ok` fields before string matching. Explicit `ok=False` is failed; uncertain/cancelled/timeout statuses are handled. |
| Explicit success/failure and retry policy | **FIXED BUT INSUFFICIENTLY TESTED** | Success phrases can be recognized; known failure phrases take precedence over success phrases. Non-idempotent actions remain single-attempt and exceptions become uncertain. The regression tests cover only selected samples. |
| Ambiguous strings | **PARTIALLY FIXED** | Unrecognized strings become uncertain, but `_SUCCESS_TEXT_RE` includes broad positive tokens (`you have`, `no matching`, `completed`, `found`) without handling negation. Independent read-only probes produced: `"No matching result found." -> completed`, `"You have no shutdown privileges." -> completed`, and `"Operation not completed." -> completed`. These are clear false-success cases and directly violate the no-false-completion objective. |
| Timeout structured outcome in planner | **PARTIALLY FIXED** | Classifier returns `timeout`, but the non-confirmation planner branch has no dedicated timeout status handling; it falls into the generic `else` path and marks the step failed. For a side effect with uncertain execution, this can understate uncertainty. |

## Complete execution-path observations

- Primary WhatsApp path: router → canonical intent → `check_permission()` → `execute_intent()` → confirmation prompt for call/message → pending-confirmation handler maps/revalidates → helper execution.
- Chat opening intentionally does not require confirmation because it does not itself call or send.
- `vision.py::execute_intent("confirm_action", ...)` is a separate path that can approve a pending shutdown/restart without calling `has_pending_confirmation()` or revalidating. A mocked direct call executed an expired pending restart in this audit.
- `modules/whatsapp.py` send/call helpers have no intrinsic confirmation enforcement. Policy enforcement exists at the Vision dispatcher but is not an invariant of the helper boundary.
- The system shutdown helper itself also has no permission/confirmation check; the ordinary UI path gates it, but direct calls can bypass the UI confirmation.

## Windows startup observations

- Current `run_vision_silent.vbs` and its generator template are synchronized.
- Current project shortcut resolves to `wscript.exe` plus the project VBS and uses the project folder as working directory. The shortcut is a normal visible-HUD launch (no `--background`).
- Current user Startup folder contains no `VisionAI_Startup.vbs`; Windows logon startup is not currently registered at the default path.
- `modules/startup.py::enable_startup()` emits a logon script that uses the project venv and `--background`, but it also rewrites the root VBS. Do not treat a test that calls this function as read-only.
- No real launch, background microphone, logon startup, or shortcut-vs-startup mutex interaction was exercised.

## Test verification

### Independently executed

| Suite/check | Result | Limits / side effects |
|---|---|---|
| `tests/test_critical_repairs.py` | **Passed** | Includes simulated planner/security and a cross-process mutex holder. Audit logging was suppressed. The suite terminates the child process it creates in its `finally` block. This was a test-owned child, not an unrelated/user process, but executing it was contrary to the instruction not to run tests that terminate processes. No unrelated process was targeted. |
| `tests/test_phase4_final_stabilization.py` | **Passed** (4.65 ms average offscreen input-bar render in this run) | Uses simulated planner/UI logic and temporary files; does not test a live HUD or actual clipboard. Audit writes were confined to the suite’s temporary path. |
| `tests/test_phase1_chess_and_routing.py` | **Passed** | Uses temporary SQLite databases and does not exercise the repair areas under review. |
| In-memory outcome probes | **Reproduced false successes** | No project files written. See examples above. |
| In-memory expired `confirm_action` probe | **Reproduced bypass** | `execute_shutdown` was mocked; no system command was run. Context was cleared after the probe. |
| Read-only shortcut/template/startup-folder inspection | **Completed** | Template matched root VBS; desktop target and working directory observed; default Startup script absent. |

### Inspected but not executed

- `tests/test_third_repair.py`: not run because its default function calls `startup.enable_startup()`, which rewrites project `run_vision_silent.vbs`, and its timeout test calls `vision.process_command()`, which writes application state/audit data. Its source assertions do not test the direct `confirm_action` bypass, exact deadline boundary, successful/denied WhatsApp call fulfillment, direct helper bypass, real shutdown state, or negative outcome strings like the reproduced examples.
- `tests/test_second_repair.py`: not run because its default software test invokes `vision.process_command()` and can write state/audit data; its `--real-windows` portion launches/stops processes.
- `tests/test_phase7_integration.py`: not run because it invokes `enable_startup()`, which writes the project VBS and a Startup-folder script.

The third-repair report’s suite results are claims, not independently verified results in this audit. No physical mic/camera, live WhatsApp, Windows logon startup, actual system restart/shutdown, live OAuth, or online service behavior was tested.

## Exact files and functions inspected

- `VISION_THIRD_REPAIR_REPORT.md` and the three earlier audit/verification reports named in the request
- `modules/router.py::match_deterministic_intent()` (WhatsApp routes)
- `modules/security.py::CAPABILITY_POLICY`, `_validate_intent_args()`, `check_permission()`, `validate_safe_windows_path()`, `validate_safe_url()`
- `modules/whatsapp.py::prepare_whatsapp_call()`, `prepare_whatsapp_message()`, `execute_whatsapp_call()`, `execute_whatsapp_message()`, `open_whatsapp_chat()`
- `modules/context.py::ConversationContext.set_confirmation()`, `has_pending_confirmation()`, `consume_expired_confirmation()`, `clear_confirmation()`
- `modules/task_planner.py::classify_executor_outcome()`, `TaskPlanner.complete_pending_confirmation()`, `TaskPlanner.execute_plan()`
- `modules/system.py::execute_shutdown()`
- `vision.py::execute_intent()`, `vision.py::process_command()`, `vision.py::main()`
- `modules/startup.py::generate_silent_launcher_vbs()`, `enable_startup()`
- `run_vision_silent.vbs`, `run_vision.bat`, `create_shortcut.ps1`, `stop_vision.bat`
- The six requested test files, with execution status above

## Remaining risks and acceptance readiness

The main blocking findings are the expired-confirmation bypass through `confirm_action`, callable WhatsApp/system helpers without intrinsic confirmation enforcement, false-positive successful outcome classification, and reporting a scheduled OS shutdown/restart as a completed planner task. Startup scripts are materially improved, but actual Windows logon registration and the interaction between its background mutex owner and a later desktop shortcut remain unverified.

**Not ready for full physical acceptance testing.** Safe microphone/camera/UI smoke checks can be performed separately, but do not use real WhatsApp calls/messages or real shutdown/restart as acceptance tests while the direct confirmation bypass and outcome-reporting gaps remain. Live OAuth and actual webcam tracking still require separate manual testing after the software safety path is verified.
