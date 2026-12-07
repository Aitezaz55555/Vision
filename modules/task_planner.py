"""
VISION AI - Multi-Step Autonomous Task Planner & Executor
Breaks compound natural-language requests into ordered, controlled steps using
existing Vision modules, validates explicit structured step outcomes
(completed/failed/cancelled/uncertain), tracks confirmation/resume state
accurately, and prevents unsafe retries of non-idempotent actions.

Note: Task state is in-memory for the active session only (no cross-restart recovery).
"""

import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from modules.context import ConversationContext
from modules.router import match_deterministic_intent
from modules.security import check_permission, log_audit_event

_ACTION_VERB_RE = re.compile(
    r"\b(?:open|launch|start|close|switch|focus|search|find|look up|create|make|list|"
    r"check|tell me|show|minimize|maximize|play|watch|draft|send|connect|remind|restart|shut\s*down|call)\b",
    re.I,
)

# Only strictly idempotent read-only actions may be retried on transient exception.
IDEMPOTENT_READ_ONLY_INTENTS = frozenset({
    "battery",
    "system_ram",
    "performance",
    "system_info",
    "get_time",
    "get_date",
    "list_running_apps",
    "list_files",
    "recent_files",
    "check_app_running",
    "chess_status",
    "chess_suggest",
    "email_unread",
    "email_list",
    "search",
    "search_followup",
    "recall_memory",
    "list_memories",
    "show_notes",
    "list_reminders",
})

_FAILURE_TEXT_RE = re.compile(
    r"(?:^error\b|failed\b|could not\b|cannot\b|unable to\b|permission denied\b|"
    r"blocked\b|timed out\b|timeout\b|not currently (?:open|running)\b|"
    r"unavailable\b|auth(?:entication)? (?:required|failed)\b|"
    r"not configured\b|sorry sir,\s*i could not)",
    re.I,
)

_UNCERTAIN_TEXT_RE = re.compile(
    r"(?:uncertain\b|ambiguous\b|clarify\b|which application\b|did not get\b|may have\b|might have\b)",
    re.I,
)

_SUCCESS_TEXT_RE = re.compile(
    r"\b(?:opened|opening|launched|launching|closed|switched|created|already exists|"
    r"found|saved|updated|muted|unmuted|minimized|maximized|restored|sent|draft|"
    r"connected|recorded|completed|done|ok|battery|ram|cpu|uptime|chess|note|reminder|"
    r"volume|screenshot|photo|turn:|you have|retrieved|no matching|recently modified|"
    r"restarting|shutting down|locking|executed|recovered)\b",
    re.I,
)


def classify_executor_outcome(raw_result: Any) -> Tuple[str, str]:
    """
    Explicitly validate a step executor's return value.
    Prefers structured dicts {'ok': bool, 'status': ..., 'message': ...}.
    Returns (status, message) where status is:
      'completed' | 'failed' | 'uncertain' | 'cancelled' | 'timeout'
    Ambiguous strings that match neither known success nor failure become 'uncertain'.
    """
    if isinstance(raw_result, dict):
        msg = str(raw_result.get("message") or raw_result.get("result") or "").strip()
        st = str(raw_result.get("status") or "").lower().strip()
        if st in ("cancelled", "canceled"):
            return "cancelled", msg or "Cancelled."
        if st == "timeout":
            return "timeout", msg or "Timed out."
        if st == "uncertain":
            return "uncertain", msg or "Step outcome is uncertain."
        if raw_result.get("ok") is False or st in ("failed", "error", "blocked"):
            return "failed", msg or "Step failed."
        if raw_result.get("ok") is True and st in ("", "ok", "completed"):
            return "completed", msg
        if st == "completed":
            return "completed", msg
        return "uncertain", msg or "Executor returned ambiguous structured outcome."

    msg = str(raw_result or "").strip()
    if not msg:
        return "uncertain", "Step produced no confirmation output."
    if _UNCERTAIN_TEXT_RE.search(msg):
        return "uncertain", msg
    if _FAILURE_TEXT_RE.search(msg):
        return "failed", msg
    if _SUCCESS_TEXT_RE.search(msg):
        return "completed", msg
    return "uncertain", f"Ambiguous outcome: {msg}"


def split_multistep_clauses(command: str) -> List[str]:
    """Split a compound command into ordered actionable clauses."""
    raw = (command or "").strip()
    if not raw or raw.endswith("?"):
        return [raw] if raw else []

    if re.match(r"^(?:remember|save|note|explain|what|why|how|who|play\s+chess)\b", raw, re.I):
        return [raw]

    parts = [p.strip(" ,.") for p in re.split(r"\s*(?:,\s*then\b|,|\bthen\b|\band\s+then\b)\s*", raw, flags=re.I) if p.strip(" ,.")]
    if len(parts) == 1:
        and_parts = [p.strip(" ,.") for p in re.split(r"\s+\band\b\s+", raw, flags=re.I) if p.strip(" ,.")]
        if len(and_parts) >= 2 and all(_ACTION_VERB_RE.match(p) for p in and_parts):
            parts = and_parts
    else:
        expanded: List[str] = []
        for p in parts:
            sub = [s.strip(" ,.") for s in re.split(r"\s+\band\b\s+", p, flags=re.I) if s.strip(" ,.")]
            if len(sub) >= 2 and all(_ACTION_VERB_RE.match(s) for s in sub):
                expanded.extend(sub)
            else:
                expanded.append(p)
        parts = expanded

    if len(parts) < 2:
        return [raw]

    verb_hits = sum(1 for p in parts if _ACTION_VERB_RE.search(p))
    return parts if verb_hits >= 2 else [raw]


def is_multistep_request(command: str) -> bool:
    return len(split_multistep_clauses(command)) >= 2


class TaskRun:
    """In-memory state of an active or paused multi-step task."""

    def __init__(self, goal: str, clauses: List[str]):
        self.goal = goal
        self.steps: List[Dict[str, Any]] = [
            {"index": i + 1, "clause": c, "intent": "", "status": "pending", "result": "", "error": ""}
            for i, c in enumerate(clauses)
        ]
        self.current_index: int = 0
        self.pending_step_index: Optional[int] = None
        self.status: str = "pending"
        self.cancel_event = threading.Event()
        self.pause_event = threading.Event()
        self.started_at = time.time()


class TaskPlanner:
    """Controlled multi-step task orchestrator (in-memory session scope)."""

    def __init__(self):
        self._lock = threading.RLock()
        self.active_task: Optional[TaskRun] = None
        self.paused_task: Optional[TaskRun] = None

    def cancel_active(self) -> Tuple[bool, str]:
        with self._lock:
            t = self.active_task or self.paused_task
            if not t:
                return False, "No active multi-step task to cancel."
            t.cancel_event.set()
            if t.pending_step_index is not None and 0 <= t.pending_step_index < len(t.steps):
                t.steps[t.pending_step_index]["status"] = "cancelled"
                t.pending_step_index = None
            t.status = "cancelled"
            self.active_task = None
            self.paused_task = None
            log_audit_event("task_cancel", target=t.goal, status="cancelled")
            return True, f"Cancelled task: {t.goal}."

    def pause_active(self) -> Tuple[bool, str]:
        with self._lock:
            if not self.active_task:
                return False, "No running multi-step task to pause."
            self.active_task.pause_event.set()
            self.active_task.status = "paused"
            self.paused_task = self.active_task
            return True, f"Paused task at step {self.active_task.current_index + 1} of {len(self.active_task.steps)}."

    def complete_pending_confirmation(
        self,
        approved: bool,
        ok: bool = False,
        message: str = "",
        status: str = "",
    ) -> Optional[Dict[str, Any]]:
        """
        Feed the actual outcome of a confirmed/denied/timed-out step back into the paused TaskRun.
        Never marks a pending step completed unless approved=True and ok=True.
        """
        with self._lock:
            t = self.paused_task
            if not t or t.pending_step_index is None:
                return None

            idx = t.pending_step_index
            step = t.steps[idx]
            t.pending_step_index = None

            if not approved:
                if status == "timeout":
                    step["status"] = "timeout"
                    step["error"] = message or "Confirmation timed out."
                    t.status = "timeout"
                    # Keep pending_step_index set? No, mark timed out and block skip on resume
                    t.cancel_event.set()
                else:
                    step["status"] = status if status in ("cancelled", "failed") else "cancelled"
                    step["error"] = message or "User denied confirmation."
                    t.cancel_event.set()
                    t.status = "cancelled" if step["status"] == "cancelled" else "failed"
                self.paused_task = None
                log_audit_event("task_confirmation", target=step["clause"], status=step["status"])
                return {
                    "ok": False,
                    "status": t.status,
                    "step_index": idx + 1,
                    "message": step["error"],
                }

            if ok and status not in ("failed", "error", "uncertain", "cancelled"):
                step["status"] = "completed"
                step["result"] = message or "Confirmed and executed."
            elif status == "uncertain":
                step["status"] = "uncertain"
                step["error"] = message or "Confirmed action outcome is uncertain."
            else:
                step["status"] = "failed"
                step["error"] = message or "Confirmed action failed."

            t.current_index = idx + 1
            log_audit_event("task_confirmation", target=step["clause"], status=step["status"])
            return {
                "ok": step["status"] == "completed",
                "status": step["status"],
                "step_index": idx + 1,
                "message": step["result"] or step["error"],
            }

    def _aggregate_step_outcomes(self, task_run: TaskRun) -> Tuple[List[str], List[str], List[str]]:
        completed_msgs: List[str] = []
        failed_msgs: List[str] = []
        uncertain_msgs: List[str] = []
        for s in task_run.steps:
            st = s["status"]
            idx = s["index"]
            intent = s.get("intent") or "step"
            if st == "completed":
                completed_msgs.append(f"Step {idx} ({intent}): {s['result']}")
            elif st == "failed":
                failed_msgs.append(f"Step {idx} failed ({intent}): {s['error']}")
            elif st == "uncertain":
                uncertain_msgs.append(f"Step {idx} uncertain ({intent}): {s['error']}")
        return completed_msgs, failed_msgs, uncertain_msgs

    def execute_plan(
        self,
        goal: str,
        context: ConversationContext,
        step_executor: Callable[[str, Dict[str, Any], str], Any],
        state_callback: Optional[Callable[..., None]] = None,
        task_run: Optional[TaskRun] = None,
    ) -> Dict[str, Any]:
        """
        Execute a multi-step plan sequentially with capability validation,
        idempotency-aware retry rules, explicit outcome classification,
        and accurate confirmation/resume tracking.
        """
        if task_run is None:
            clauses = split_multistep_clauses(goal)
            task_run = TaskRun(goal, clauses)
        else:
            if task_run.pending_step_index is not None:
                return {
                    "ok": False,
                    "status": "awaiting_confirmation",
                    "completed": [],
                    "failed": [],
                    "uncertain": [],
                    "summary": f"Step {task_run.pending_step_index + 1} is still awaiting confirmation before resuming.",
                }
            task_run.pause_event.clear()

        with self._lock:
            self.active_task = task_run
            task_run.status = "running"

        for idx in range(task_run.current_index, len(task_run.steps)):
            task_run.current_index = idx
            if task_run.cancel_event.is_set():
                task_run.status = "cancelled"
                break
            if task_run.pause_event.is_set():
                task_run.status = "paused"
                comp, fail, unc = self._aggregate_step_outcomes(task_run)
                return {
                    "ok": False,
                    "status": "paused",
                    "completed": comp,
                    "failed": fail,
                    "uncertain": unc,
                    "summary": f"Task paused at step {idx + 1} of {len(task_run.steps)}.",
                }

            step = task_run.steps[idx]
            clause = step["clause"]
            step["status"] = "running"

            if state_callback:
                try:
                    state_callback("processing", text=clause, hud_status=f"TASK STEP {idx + 1}/{len(task_run.steps)}")
                except Exception:
                    pass

            intent, args = self._resolve_clause_intent(clause, context)
            step["intent"] = intent
            allowed, reason, req_conf = check_permission(intent, args, raw_text=clause)
            if not allowed:
                step["status"] = "failed"
                step["error"] = reason
                log_audit_event("task_step", target=f"{intent}:{clause}", status="blocked", details={"reason": reason})
                continue

            if req_conf:
                step["status"] = "awaiting_confirmation"
                task_run.pending_step_index = idx
                task_run.current_index = idx  # Stay on pending step until confirmation outcome arrives
                task_run.status = "paused"
                with self._lock:
                    self.paused_task = task_run
                    self.active_task = None
                out = step_executor(intent, args, clause)
                out_msg = out.get("message", "") if isinstance(out, dict) else str(out or "")
                comp, fail, unc = self._aggregate_step_outcomes(task_run)
                return {
                    "ok": True,
                    "status": "awaiting_confirmation",
                    "completed": comp,
                    "failed": fail,
                    "uncertain": unc,
                    "summary": out_msg or f"Step {idx + 1} requires confirmation before proceeding.",
                }

            if intent == "clarify_action":
                step["status"] = "uncertain"
                step["error"] = f"Ambiguous step: '{clause}'"
                continue

            max_attempts = 2 if intent in IDEMPOTENT_READ_ONLY_INTENTS else 1
            last_err = ""
            raw_res: Any = None
            raised = False

            for attempt in range(max_attempts):
                if task_run.cancel_event.is_set():
                    break
                try:
                    raw_res = step_executor(intent, args, clause)
                    raised = False
                    break
                except Exception as e:
                    raised = True
                    last_err = str(e)
                    if attempt + 1 < max_attempts:
                        time.sleep(0.1)

            if task_run.cancel_event.is_set():
                step["status"] = "cancelled"
                task_run.status = "cancelled"
                break

            if raised:
                if intent in IDEMPOTENT_READ_ONLY_INTENTS:
                    step["status"] = "failed"
                    step["error"] = last_err
                else:
                    step["status"] = "uncertain"
                    step["error"] = f"Exception during non-idempotent action (not retried): {last_err}"
                log_audit_event("task_step", target=f"{intent}:{clause}", status=step["status"], details={"error": last_err})
                continue

            outcome, msg = classify_executor_outcome(raw_res)
            if outcome == "completed":
                step["status"] = "completed"
                step["result"] = msg
            elif outcome == "cancelled":
                step["status"] = "cancelled"
                task_run.cancel_event.set()
                task_run.status = "cancelled"
                break
            elif outcome == "uncertain":
                step["status"] = "uncertain"
                step["error"] = msg
            else:
                step["status"] = "failed"
                step["error"] = msg

            log_audit_event("task_step", target=f"{intent}:{clause}", status=step["status"])

        with self._lock:
            if self.active_task is task_run:
                self.active_task = None
            if self.paused_task is task_run and task_run.status != "paused":
                self.paused_task = None

        completed_msgs, failed_msgs, uncertain_msgs = self._aggregate_step_outcomes(task_run)

        if task_run.cancel_event.is_set():
            final_status = "cancelled"
        elif failed_msgs or uncertain_msgs:
            if completed_msgs:
                final_status = "partial"
            elif uncertain_msgs and not failed_msgs:
                final_status = "uncertain"
            else:
                final_status = "failed"
        else:
            final_status = "completed"
        task_run.status = final_status

        summary_parts = []
        if completed_msgs:
            summary_parts.append("Completed: " + "; ".join(completed_msgs))
        if uncertain_msgs:
            summary_parts.append("Uncertain: " + "; ".join(uncertain_msgs))
        if failed_msgs:
            summary_parts.append("Failed: " + "; ".join(failed_msgs))
        if final_status == "cancelled":
            summary_parts.append("Task was cancelled.")
        summary = " ".join(summary_parts) or "Task finished."

        return {
            "ok": final_status == "completed",
            "status": final_status,
            "completed": completed_msgs,
            "failed": failed_msgs,
            "uncertain": uncertain_msgs,
            "summary": summary,
        }

    def _resolve_clause_intent(self, clause: str, context: ConversationContext) -> Tuple[str, Dict[str, Any]]:
        c_low = clause.lower().strip()
        if re.search(r"\bopen\s+(?:the\s+)?(?:best|top|first)\s+result\b", c_low):
            return "open_search_source", {"index": 1, "query": clause}
        if re.search(r"\b(?:which|what)\s+files\s+(?:were\s+)?modified\s+recently\b", c_low):
            return "recent_files", {"folder": context.last_folder or "project"}
        intent, args = match_deterministic_intent(clause, context)
        return (intent or "chat"), (args or {})


_default_planner: Optional[TaskPlanner] = None


def get_task_planner() -> TaskPlanner:
    global _default_planner
    if _default_planner is None:
        _default_planner = TaskPlanner()
    return _default_planner
