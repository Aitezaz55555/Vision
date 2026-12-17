"""
VISION AI - Consistent Action Result Contract
Provides a structured lifecycle and verification contract for all desktop,
browser, email, and system actions:
- STARTED: Dispatch or confirmation workflow initiated; completion not yet reached
- COMPLETED: Action executed and verified with evidence
- FAILED: Action could not be dispatched, was denied, or failed verification
- UNCERTAIN: Dispatch occurred, but outcome could not be verified
"""

from dataclasses import dataclass, field
import re
from typing import Any, Dict, Optional


class ActionStatus:
    STARTED = "STARTED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    UNCERTAIN = "UNCERTAIN"


VALID_ACTION_STATUSES = frozenset({
    ActionStatus.STARTED,
    ActionStatus.COMPLETED,
    ActionStatus.FAILED,
    ActionStatus.UNCERTAIN,
})

_FAILURE_TEXT_RE = re.compile(
    r"(?:^error\b|failed\b|could not\b|cannot\b|unable to\b|permission denied\b|"
    r"unauthorized\b|unsafe\b|invalid\b|blocked\b|timed out\b|timeout\b|"
    r"not currently (?:open|running)\b|unavailable\b|auth(?:entication)? (?:required|failed)\b|"
    r"not configured\b|does not appear to be installed\b|no active window\b|"
    r"sorry sir,\s*i could not|do not know that app\b|did not get\b)",
    re.I,
)

_UNCERTAIN_TEXT_RE = re.compile(
    r"(?:uncertain\b|ambiguous\b|clarify\b|which application\b|"
    r"may have\b|might have\b|could not verify\b|not sure\b)",
    re.I,
)

_STARTED_TEXT_RE = re.compile(
    r"(?:please confirm\b|say yes to confirm\b|launch requested\b|confirmation required\b)",
    re.I,
)

_SUCCESS_TEXT_RE = re.compile(
    r"\b(?:opened|opening|launched|launching|closed|switched|created|already exists|"
    r"found|saved|updated|muted|unmuted|minimized|maximized|restored|sent|draft|"
    r"connected|recorded|completed|done|ok|battery|ram|cpu|uptime|chess|note|reminder|"
    r"volume|screenshot|photo|turn:|you have|retrieved|no matching|recently modified|"
    r"restarting|shutting down|locking|executed|recovered|set to)\b",
    re.I,
)


@dataclass
class ActionResult:
    action: str
    status: str
    message: str
    evidence: Dict[str, Any] = field(default_factory=dict)
    error: str = ""
    target: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.status == ActionStatus.COMPLETED

    def to_dict(self) -> Dict[str, Any]:
        norm_status = self.status.lower()
        return {
            "action": self.action,
            "ok": self.status == ActionStatus.COMPLETED,
            "status": norm_status,
            "action_status": self.status,
            "message": self.message,
            "evidence": dict(self.evidence),
            "error": self.error,
            "target": self.target,
        }


def make_action_result(
    action: str,
    status: str,
    message: str,
    evidence: Optional[Dict[str, Any]] = None,
    error: str = "",
    target: Optional[str] = None,
) -> ActionResult:
    st = str(status or ActionStatus.UNCERTAIN).upper()
    if st not in VALID_ACTION_STATUSES:
        st = ActionStatus.UNCERTAIN
    return ActionResult(
        action=action,
        status=st,
        message=str(message or ""),
        evidence=dict(evidence or {}),
        error=str(error or ""),
        target=target,
    )


def normalize_action_result(
    action: str,
    raw_result: Any,
    evidence: Optional[Dict[str, Any]] = None,
    target: Optional[str] = None,
) -> ActionResult:
    """
    Convert any handler return value (ActionResult, dict, (ok, msg[, extra]) tuple, or str)
    into a consistent ActionResult. Never blindly treats an arbitrary nonempty string as COMPLETED.
    """
    if isinstance(raw_result, ActionResult):
        return raw_result

    if isinstance(raw_result, dict):
        msg = str(raw_result.get("message") or raw_result.get("result") or "").strip()
        raw_st = str(raw_result.get("action_status") or raw_result.get("status") or "").strip().upper()
        ev = dict(raw_result.get("evidence") or evidence or {})
        err = str(raw_result.get("error") or "")
        tgt = raw_result.get("target", target)

        if raw_st in ("CANCELLED", "CANCELED"):
            return make_action_result(action, ActionStatus.FAILED, msg or "Cancelled.", ev, error=err or "cancelled", target=tgt)
        if raw_st == "TIMEOUT":
            return make_action_result(action, ActionStatus.FAILED, msg or "Timed out.", ev, error=err or "timeout", target=tgt)
        if raw_st in VALID_ACTION_STATUSES:
            return make_action_result(action, raw_st, msg, ev, error=err, target=tgt)
        if raw_result.get("ok") is False or raw_st in ("ERROR", "BLOCKED"):
            return make_action_result(action, ActionStatus.FAILED, msg or "Action failed.", ev, error=err or raw_st.lower() or "failed", target=tgt)
        if raw_result.get("ok") is True and raw_st in ("", "OK", "EMPTY"):
            return make_action_result(action, ActionStatus.COMPLETED, msg, ev, error=err, target=tgt)
        return make_action_result(action, ActionStatus.UNCERTAIN, msg or "Ambiguous structured outcome.", ev, error=err, target=tgt)

    if isinstance(raw_result, tuple) and len(raw_result) >= 2 and isinstance(raw_result[0], bool):
        ok_flag = raw_result[0]
        msg = str(raw_result[1] or "").strip()
        tgt = raw_result[2] if len(raw_result) >= 3 else target
        if ok_flag:
            if _UNCERTAIN_TEXT_RE.search(msg):
                return make_action_result(action, ActionStatus.UNCERTAIN, msg, evidence or {}, target=tgt)
            return make_action_result(action, ActionStatus.COMPLETED, msg, evidence or {"adapter": "tuple"}, target=tgt)
        return make_action_result(action, ActionStatus.FAILED, msg or "Action failed.", evidence or {"adapter": "tuple"}, error="handler_returned_false", target=tgt)

    msg = str(raw_result or "").strip()
    if not msg:
        return make_action_result(action, ActionStatus.UNCERTAIN, "Action produced no confirmation output.", evidence or {}, target=target)
    if _FAILURE_TEXT_RE.search(msg):
        return make_action_result(action, ActionStatus.FAILED, msg, evidence or {"adapter": "legacy_str"}, error="failure_text_detected", target=target)
    if _STARTED_TEXT_RE.search(msg):
        return make_action_result(action, ActionStatus.STARTED, msg, evidence or {"adapter": "legacy_str"}, target=target)
    if _UNCERTAIN_TEXT_RE.search(msg):
        return make_action_result(action, ActionStatus.UNCERTAIN, msg, evidence or {"adapter": "legacy_str"}, target=target)
    if _SUCCESS_TEXT_RE.search(msg):
        return make_action_result(action, ActionStatus.COMPLETED, msg, evidence or {"adapter": "legacy_str"}, target=target)
    return make_action_result(action, ActionStatus.UNCERTAIN, msg, evidence or {"adapter": "legacy_str"}, target=target)
