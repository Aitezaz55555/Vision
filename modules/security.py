r"""
VISION AI - Centralized Capability-Based Security, Argument Validation & Audit Log
Deny-by-default permission model:
- Only explicitly registered intents in CAPABILITY_POLICY are permitted.
- Enforced at both routing/planning entry points AND execution boundaries.
- Component-aware Windows path canonicalization (blocks traversal, namespace
  prefixes \\?\ / \\.\, UNC shares, junction/symlink escapes, and system roots).
- Strict urllib.parse URL validation (http/https only, valid host, no creds).
- Consequential external actions, destructive operations, and communication
  sending require explicit user confirmation and revalidation at fulfillment.
- Appends redacted JSONL audit events to data/logs/audit.jsonl.
"""

import json
import os
import re
import threading
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple

SCRIPT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AUDIT_LOG_PATH = os.path.join(SCRIPT_DIR, "data", "logs", "audit.jsonl")

_audit_lock = threading.Lock()

CAPABILITY_POLICY: Dict[str, str] = {
    # Conversational & TTS
    "chat": "read_only",
    "confirm_action": "control",
    "clarify_action": "read_only",
    "stop": "control",
    "sleep": "control",
    "tts_stop": "control",
    "tts_repeat": "read_only",
    "tts_continue": "read_only",
    "tts_slower": "control",
    "tts_faster": "control",
    "tts_disable_speech": "control",
    "tts_enable_speech": "control",
    "dictation_start": "control",
    "dictation_stop": "control",
    "set_sensitivity": "control",
    "enroll_voice": "control",
    "introduce": "read_only",
    "interface": "control",
    # System read-only & controls
    "battery": "read_only",
    "system_ram": "read_only",
    "performance": "read_only",
    "system_info": "read_only",
    "get_time": "read_only",
    "get_date": "read_only",
    "list_running_apps": "read_only",
    "task_manager": "local_action",
    "settings": "local_action",
    "screenshot": "local_action",
    "take_photo": "local_action",
    "volume_set": "local_action",
    "volume_up": "local_action",
    "volume_down": "local_action",
    "volume_mute": "local_action",
    "volume_unmute": "local_action",
    "window_minimize": "local_action",
    "window_maximize": "local_action",
    "window_restore": "local_action",
    "lock_workstation": "local_action",
    # Apps
    "open_app": "local_action",
    "close_app": "local_action",
    "switch_app": "local_action",
    "check_app_running": "read_only",
    "open_project_vscode": "local_action",
    # Files & Folders
    "open_folder": "local_action",
    "list_files": "read_only",
    "find_files": "read_only",
    "recent_files": "read_only",
    "create_folder": "local_action",
    "summarize_document": "read_only",
    # Memory & Reminders
    "set_name": "memory_write",
    "get_name": "read_only",
    "save_memory_structured": "memory_write",
    "update_memory": "memory_write",
    "save_preference": "memory_write",
    "recall_memory": "read_only",
    "list_memories": "read_only",
    "forget_memory": "sensitive_confirmed",
    "clear_memory": "sensitive_confirmed",
    "add_note": "memory_write",
    "add_project_note": "memory_write",
    "show_notes": "read_only",
    "clear_notes": "sensitive_confirmed",
    "history": "read_only",
    "add_reminder": "local_action",
    "list_reminders": "read_only",
    "cancel_reminders": "local_action",
    # Chess
    "chess_new": "local_action",
    "chess_move": "local_action",
    "chess_status": "read_only",
    "chess_suggest": "read_only",
    "chess_end": "local_action",
    # Internet & Integrations
    "open_site": "external_network",
    "search": "external_network",
    "search_followup": "read_only",
    "open_search_source": "external_network",
    "play_song": "external_network",
    "youtube_open": "external_network",
    "media_control": "local_action",
    "email_connect": "external_network",
    "email_unread": "external_network",
    "email_list": "external_network",
    "email_draft": "external_network",
    "email_send_request": "sensitive_confirmed",
    "whatsapp_message": "sensitive_confirmed",
    "whatsapp_call": "sensitive_confirmed",
    "whatsapp_open_chat": "external_network",
    # Destructive system actions
    "shutdown_request": "sensitive_confirmed",
    "restart_request": "sensitive_confirmed",
    # Multi-step task controls
    "task_plan": "control",
    "task_cancel": "control",
    "task_pause": "control",
    "task_resume": "control",
}

CONFIRMATION_REQUIRED_INTENTS = frozenset({
    intent for intent, tier in CAPABILITY_POLICY.items() if tier == "sensitive_confirmed"
})

DANGEROUS_SHELL_RE = re.compile(
    r"(?:"
    r"\b(?:rm\s+-rf|del\s+/[fq]|rmdir\s+/s|format\s+[a-z]:|"
    r"powershell(?:\.exe)?\s+(?:-enc|-e\b|-command|-c\b)|"
    r"pwsh(?:\.exe)?\s+(?:-enc|-c\b)|"
    r"cmd(?:\.exe)?\s+/[ck]|"
    r"invoke-expression|\biex\b|mshta|rundll32|regsvr32|certutil|bitsadmin|"
    r"reg\s+(?:add|delete)|net\s+user|schtasks\s+/create|wmic\s+process)\b"
    r"|[`]|&&|\|\||;\s*\w|\$\([^)]+\)"
    r")",
    re.IGNORECASE,
)

_SHELL_META_RE = re.compile(r"[;&|`$<>]")
_WIN_NAMESPACE_RE = re.compile(r"^(?:\\\\[?.]\\|//[?.]/|\\\\[^\\])")

_FORBIDDEN_CANONICAL_ROOTS = tuple(
    os.path.normcase(os.path.realpath(os.path.abspath(p)))
    for p in (
        os.environ.get("SystemRoot", r"C:\Windows"),
        os.environ.get("ProgramFiles", r"C:\Program Files"),
        os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        os.environ.get("ProgramData", r"C:\ProgramData"),
    )
    if p
)

_SECRET_REDACT_RE = re.compile(
    r"((?:password|passwd|pwd|api[_-]?key|secret[_-]?key|token|bearer|authorization)\s*[:=]\s*)\S+"
    r"|(\bsk-[A-Za-z0-9]{16,}\b)"
    r"|(eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,})",
    re.IGNORECASE,
)


def redact_sensitive(text: str) -> str:
    if not text:
        return ""
    def _sub(m):
        if m.group(1):
            return m.group(1) + "[REDACTED]"
        return "[REDACTED_KEY]"
    return _SECRET_REDACT_RE.sub(_sub, str(text))


def log_audit_event(
    action: str,
    actor: str = "system",
    target: str = "",
    status: str = "ok",
    requires_confirmation: bool = False,
    details: Optional[Dict[str, Any]] = None,
    audit_path: Optional[str] = None,
):
    """Append a structured, redacted audit event to data/logs/audit.jsonl."""
    path = audit_path or AUDIT_LOG_PATH
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)

    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "actor": str(actor),
        "action": str(action),
        "target": redact_sensitive(str(target))[:240],
        "status": str(status),
        "requires_confirmation": bool(requires_confirmation),
        "details": {k: redact_sensitive(str(v))[:200] for k, v in (details or {}).items()},
    }
    line = json.dumps(entry, ensure_ascii=False)
    with _audit_lock:
        with open(path, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def _is_under_root(candidate: str, root: str) -> bool:
    """Component-aware path containment check."""
    try:
        return os.path.commonpath([candidate, root]) == root
    except ValueError:
        return False


def validate_safe_windows_path(raw_path: str, allowed_roots: Optional[Tuple[str, ...]] = None) -> Tuple[bool, str]:
    r"""
    Canonicalize a Windows path (resolving junctions/symlinks via realpath) and enforce:
    - No Windows device/UNC namespace prefixes (\\?\, \\.\, \\server\share)
    - No traversal ('..') or alternate data streams (':' outside drive letter)
    - Not inside protected Windows system directories (component-aware)
    - Optionally constrained within allowed_roots
    """
    s = str(raw_path or "").strip()
    if not s:
        return False, "Missing path."
    if "\x00" in s or _WIN_NAMESPACE_RE.match(s):
        return False, "Windows namespace or UNC paths are not permitted."
    if any(ch in s for ch in '<>"|?*'):
        return False, "Path contains forbidden characters."

    # Reject drive-relative or ADS colons (only allow single 'X:' at start)
    colon_idx = s.find(":")
    if colon_idx != -1 and (colon_idx != 1 or not s[0].isalpha() or ":" in s[2:]):
        return False, "Malformed Windows drive or alternate data stream path."

    # Check raw segments for '..'
    norm_slashes = s.replace("/", "\\")
    if ".." in norm_slashes.split("\\"):
        return False, "Path traversal ('..') is not permitted."

    # Logical & symlink-resolved canonical paths
    logical = os.path.normcase(os.path.abspath(norm_slashes))
    resolved = os.path.normcase(os.path.realpath(logical))

    for target in (logical, resolved):
        for forbidden in _FORBIDDEN_CANONICAL_ROOTS:
            if _is_under_root(target, forbidden):
                return False, "Access to protected Windows system directories is denied."

    if allowed_roots:
        canon_roots = tuple(os.path.normcase(os.path.realpath(os.path.abspath(r))) for r in allowed_roots)
        if not any(_is_under_root(resolved, r) for r in canon_roots):
            return False, "Path escapes permitted user directories."

    return True, resolved


def validate_safe_url(raw_url: str) -> Optional[str]:
    """
    Strict URL validation using urllib.parse:
    - Allows ONLY http and https schemes
    - Requires valid hostname without whitespace, control chars, or embedded credentials
    """
    cleaned = str(raw_url or "").strip()
    if not cleaned or any(ord(c) < 32 or c.isspace() for c in cleaned):
        return None
    if ":" in cleaned and not cleaned.lower().startswith(("http://", "https://")):
        # Explicit scheme other than http/https (e.g. javascript:, file:, data:, ftp:)
        return None
    if not cleaned.lower().startswith(("http://", "https://")):
        cleaned = "https://" + cleaned
    try:
        parsed = urllib.parse.urlparse(cleaned)
        if parsed.scheme.lower() not in ("http", "https"):
            return None
        if parsed.username or parsed.password:
            return None
        host = (parsed.hostname or "").strip()
        if not host or "." not in host and host.lower() != "localhost":
            return None
        return cleaned
    except Exception:
        return None


def _validate_intent_args(intent: str, args: Dict[str, Any]) -> Tuple[bool, str]:
    """Validate action-specific arguments across registered capabilities."""
    if not isinstance(args, dict):
        return False, "Malformed action arguments (expected dictionary)."

    if intent in ("open_app", "close_app", "switch_app", "check_app_running"):
        app = str(args.get("app", "")).strip()
        if not app or _SHELL_META_RE.search(app) or len(app) > 64:
            return False, "Invalid or unsafe application target."

    elif intent == "open_project_vscode":
        proj = str(args.get("project", "vision")).strip()
        if len(proj) > 80 or _SHELL_META_RE.search(proj) or ".." in proj:
            return False, "Invalid project hint."

    elif intent == "open_site":
        site = str(args.get("site", "")).strip()
        if not site or _SHELL_META_RE.search(site):
            return False, "Invalid or unsafe website target."
        # Known alias (single word/name without scheme) or strict HTTP(S) URL
        if any(ch in site for ch in (":", "/", ".")) and validate_safe_url(site) is None:
            return False, "Unsafe or malformed website URL."

    elif intent == "create_folder":
        name = str(args.get("name", "")).strip()
        if not name or "\\" in name or "/" in name or ":" in name:
            return False, "Invalid folder name."
        ok, msg = validate_safe_windows_path(name)
        if not ok:
            return False, msg
        loc = str(args.get("location", "desktop")).lower().strip()
        if loc not in ("desktop", "documents", "downloads", "project", "workspace"):
            return False, "Unsupported folder location."

    elif intent in ("open_folder", "list_files", "recent_files"):
        folder = str(args.get("folder", "")).strip()
        if folder:
            ok, msg = validate_safe_windows_path(folder)
            if not ok:
                return False, msg

    elif intent in ("find_files", "summarize_document"):
        q = str(args.get("query", args.get("target", ""))).strip()
        if len(q) > 120 or _SHELL_META_RE.search(q) or ".." in q:
            return False, "Invalid file search query."

    elif intent == "volume_set":
        try:
            v = int(args.get("value"))
            if not (0 <= v <= 100):
                return False, "Volume level must be between 0 and 100."
        except (TypeError, ValueError):
            return False, "Volume level must be an integer."

    elif intent in ("email_draft", "email_send_request"):
        prov = str(args.get("provider", "gmail")).lower().strip()
        if prov not in ("gmail", "outlook"):
            return False, "Unsupported email provider."
        to_addr = str(args.get("to", "")).strip()
        if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", to_addr):
            return False, "Invalid recipient email address."

    elif intent in ("email_connect", "email_unread", "email_list"):
        prov = str(args.get("provider", "gmail")).lower().strip()
        if prov not in ("gmail", "outlook"):
            return False, "Unsupported email provider."

    elif intent in ("youtube_open", "play_song", "search"):
        q = str(args.get("query", args.get("song", ""))).strip()
        if len(q) > 200 or _SHELL_META_RE.search(q):
            return False, "Invalid search query."

    elif intent == "media_control":
        if str(args.get("action", "")).lower().strip() not in ("play_pause", "pause", "play", "next", "previous", "stop"):
            return False, "Invalid media control action."

    elif intent == "chess_move":
        mv = str(args.get("move", "")).strip()
        if not mv or len(mv) > 40 or _SHELL_META_RE.search(mv):
            return False, "Invalid chess move input."

    elif intent == "chess_new":
        if str(args.get("user_color", "white")).lower().strip() not in ("white", "black"):
            return False, "Invalid chess color."

    elif intent == "interface":
        if str(args.get("action", "open")).lower().strip() not in ("open", "close"):
            return False, "Invalid interface action."

    elif intent == "set_sensitivity":
        if str(args.get("level", "medium")).lower().strip() not in ("low", "medium", "high"):
            return False, "Invalid sensitivity level."

    elif intent in ("whatsapp_message", "whatsapp_call", "whatsapp_open_chat"):
        contact = str(args.get("contact", "")).strip()
        if not contact or len(contact) > 80 or _SHELL_META_RE.search(contact):
            return False, "Invalid WhatsApp contact."
        if intent == "whatsapp_message":
            msg = str(args.get("message", "")).strip()
            if not msg or len(msg) > 1000:
                return False, "Invalid or empty WhatsApp message."

    elif intent == "add_reminder":
        task = str(args.get("task", "")).strip()
        if not task or len(task) > 200:
            return False, "Invalid reminder task."

    return True, "ok"


def check_permission(intent: str, args: Optional[Dict[str, Any]] = None, raw_text: str = "") -> Tuple[bool, str, bool]:
    """
    Centralized deny-by-default capability & argument validation.
    Returns (allowed: bool, reason: str, requires_confirmation: bool).
    """
    if raw_text and DANGEROUS_SHELL_RE.search(raw_text):
        log_audit_event(intent or "raw_command", target=raw_text, status="blocked_dangerous_shell")
        return False, "Blocked potentially unsafe shell command pattern.", False

    if not intent or intent not in CAPABILITY_POLICY:
        log_audit_event(str(intent or "unknown"), target=raw_text, status="blocked_unknown_intent")
        return False, f"Unknown or unauthorized capability: '{intent}'.", False

    ok_args, arg_err = _validate_intent_args(intent, args if args is not None else {})
    if not ok_args:
        log_audit_event(intent, target=raw_text, status="blocked_invalid_args", details={"error": arg_err})
        return False, arg_err, False

    req_conf = CAPABILITY_POLICY[intent] == "sensitive_confirmed"
    return True, "allowed", req_conf
