"""
VISION AI - Permanent Personal Memory Subsystem (SQLite Authoritative Store)
Provides persistent, structured, cross-session personal memory for:
- personal: user name, communication details
- preference: explanation style, coding style, formatting preferences
- project: project names, objectives, versions, technical decisions, progress
- learning: subjects studied, learning objectives
- note: explicit long-term notes & facts

Supports:
- Duplicate prevention & upsert updates
- Update/correction provenance via memory_history
- Relevant-only retrieval for LLM prompt injection
- Safe backup & reversible JSON-to-SQLite migration
- Consistent deletion & confirmed bulk clear across SQLite + legacy JSON
"""

import json
import os
import re
import shutil
import sqlite3
import threading
from datetime import datetime
from typing import Dict, List, Optional, Tuple, Any

# Resolve absolute path to data directory
SCRIPT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(SCRIPT_DIR, "data")
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "vision_memory.db")

_db_lock = threading.RLock()

VALID_CATEGORIES = {"personal", "preference", "project", "learning", "note"}

# Sensitive word-boundary keywords & patterns that must never be stored in persistent memory
SENSITIVE_WORD_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:password|passwd|pwd|pin|api[-_]?key|apikey|secret[-_]?key|auth[-_]?token|bearer|private[-_]?key|credentials|credit[-_]?card|cvv)(?![A-Za-z0-9])",
    re.IGNORECASE,
)

SENSITIVE_PATTERNS = [
    re.compile(r"(?:password|passwd|pwd|pin)\s*[:=]\s*\S+", re.IGNORECASE),
    re.compile(r"(?:api[_-]?key|secret[_-]?key|token)\s*[:=]\s*\S+", re.IGNORECASE),
    re.compile(r"\b[A-Za-z0-9+/]{32,}={0,2}\b"),  # Base64 tokens / hashes
    re.compile(r"\b(?:bearer\s+[a-zA-Z0-9_\-\.]+)\b", re.IGNORECASE),
    re.compile(r"\b\d{4}[ -]?\d{4}[ -]?\d{4}[ -]?\d{4}\b"),  # Credit cards
    re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),  # API keys
]

_STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "am", "do", "does", "did",
    "i", "me", "my", "mine", "you", "your", "we", "our", "what", "which", "who", "how",
    "when", "where", "why", "that", "this", "these", "those", "in", "on", "at", "to", "for",
    "of", "with", "about", "currently", "please", "can", "could", "would", "should", "tell",
    "show", "give", "remember", "forget", "prefer", "use", "using", "now", "actually",
}


def _get_connection(db_path: Optional[str] = None) -> sqlite3.Connection:
    """Create a SQLite connection with WAL mode and timeout for concurrency."""
    target = db_path or DB_PATH
    parent = os.path.dirname(os.path.abspath(target))
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(target, timeout=10.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
    except Exception:
        pass
    return conn


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _safe_add_column(conn: sqlite3.Connection, table: str, column_def: str):
    col_name = column_def.split()[0]
    cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table});").fetchall()}
    if col_name not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column_def};")


def init_memory_db(db_path: Optional[str] = None):
    """Initialize memory, history, and conversation tables safely (additive schema)."""
    with _db_lock:
        conn = _get_connection(db_path)
        try:
            with conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS memories (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        category TEXT NOT NULL,
                        key TEXT NOT NULL,
                        value TEXT NOT NULL,
                        details TEXT DEFAULT '',
                        confidence REAL DEFAULT 1.0,
                        status TEXT DEFAULT 'active',
                        source TEXT DEFAULT 'explicit',
                        supersedes_id INTEGER DEFAULT NULL,
                        normalized_value TEXT DEFAULT '',
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        UNIQUE(category, key)
                    );
                """)
                # Additive migration for pre-existing tables
                _safe_add_column(conn, "memories", "status TEXT DEFAULT 'active'")
                _safe_add_column(conn, "memories", "source TEXT DEFAULT 'explicit'")
                _safe_add_column(conn, "memories", "supersedes_id INTEGER DEFAULT NULL")
                _safe_add_column(conn, "memories", "normalized_value TEXT DEFAULT ''")

                conn.execute("CREATE INDEX IF NOT EXISTS idx_memories_cat_key ON memories(category, key);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_memories_status ON memories(status);")

                conn.execute("""
                    CREATE TABLE IF NOT EXISTS memory_history (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        memory_id INTEGER,
                        category TEXT NOT NULL,
                        key TEXT NOT NULL,
                        old_value TEXT DEFAULT '',
                        new_value TEXT DEFAULT '',
                        change_type TEXT NOT NULL,
                        reason TEXT DEFAULT '',
                        changed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );
                """)

                conn.execute("""
                    CREATE TABLE IF NOT EXISTS conversation_turns (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        session_id TEXT DEFAULT 'default',
                        role TEXT NOT NULL,
                        content TEXT NOT NULL,
                        input_method TEXT DEFAULT 'voice',
                        intent TEXT DEFAULT '',
                        timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_turns_time ON conversation_turns(timestamp);")
        finally:
            conn.close()


def is_sensitive(text: str) -> bool:
    """Check if text contains passwords, private API tokens, or secrets."""
    if not text:
        return False
    if SENSITIVE_WORD_RE.search(text):
        return True
    for pattern in SENSITIVE_PATTERNS:
        if pattern.search(text):
            return True
    return False


def save_memory_detailed(
    category: str,
    key: str,
    value: str,
    details: str = "",
    source: str = "explicit",
    reason: str = "",
    db_path: Optional[str] = None,
) -> Tuple[bool, str]:
    """
    Save, update, or deduplicate a structured permanent memory record.
    Returns (success: bool, action: 'created'|'updated'|'unchanged'|'blocked'|'error').
    """
    if not key or not value:
        return False, "error"

    if is_sensitive(key) or is_sensitive(value) or is_sensitive(details):
        print("[Memory] Blocked attempt to persist sensitive credentials or tokens.")
        return False, "blocked"

    category = str(category or "").strip().lower()
    if category not in VALID_CATEGORIES:
        print(f"[Memory] Rejected unsupported memory category: {category or '(empty)'}")
        return False, "error"

    key = re.sub(r"[^a-z0-9_]+", "_", key.strip().lower()).strip("_") or "item"
    value = value.strip()
    details = details.strip()
    norm_val = _normalize_text(value)
    now_str = datetime.now().isoformat()

    with _db_lock:
        conn = _get_connection(db_path)
        try:
            with conn:
                existing = conn.execute(
                    "SELECT id, value, status, normalized_value FROM memories WHERE category = ? AND key = ? LIMIT 1;",
                    (category, key),
                ).fetchone()

                if existing:
                    if existing["status"] == "active" and _normalize_text(existing["value"]) == norm_val:
                        return True, "unchanged"
                    old_val = existing["value"]
                    conn.execute("""
                        UPDATE memories
                        SET value = ?, details = ?, status = 'active', source = ?,
                            normalized_value = ?, updated_at = ?
                        WHERE id = ?;
                    """, (value, details, source, norm_val, now_str, existing["id"]))
                    change_type = "corrected" if "correct" in reason.lower() else ("restored" if existing["status"] != "active" else "updated")
                    conn.execute("""
                        INSERT INTO memory_history (memory_id, category, key, old_value, new_value, change_type, reason, changed_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                    """, (existing["id"], category, key, old_val, value, change_type, reason, now_str))
                    return True, "updated"

                # Duplicate check across same category with different key
                dup = conn.execute(
                    "SELECT id FROM memories WHERE category = ? AND normalized_value = ? AND status = 'active' LIMIT 1;",
                    (category, norm_val),
                ).fetchone()
                if dup:
                    return True, "unchanged"

                cur = conn.execute("""
                    INSERT INTO memories (category, key, value, details, status, source, normalized_value, created_at, updated_at)
                    VALUES (?, ?, ?, ?, 'active', ?, ?, ?, ?);
                """, (category, key, value, details, source, norm_val, now_str, now_str))
                mem_id = cur.lastrowid
                conn.execute("""
                    INSERT INTO memory_history (memory_id, category, key, old_value, new_value, change_type, reason, changed_at)
                    VALUES (?, ?, ?, '', ?, 'created', ?, ?);
                """, (mem_id, category, key, value, reason, now_str))
                return True, "created"
        except Exception as e:
            print(f"[Memory] Failed to save memory ({category}/{key}): {e}")
            return False, "error"
        finally:
            conn.close()


def save_memory(category: str, key: str, value: str, details: str = "", db_path: Optional[str] = None) -> bool:
    """Backward-compatible wrapper returning True/False."""
    ok, _ = save_memory_detailed(category, key, value, details=details, db_path=db_path)
    return ok


def get_memory(key: str, category: Optional[str] = None, db_path: Optional[str] = None) -> Optional[str]:
    """Retrieve the active value of a specific memory record by key."""
    key = key.strip().lower()
    with _db_lock:
        conn = _get_connection(db_path)
        try:
            if category:
                cursor = conn.execute(
                    "SELECT value FROM memories WHERE key = ? AND category = ? AND status = 'active' LIMIT 1;",
                    (key, category.strip().lower()),
                )
            else:
                cursor = conn.execute(
                    "SELECT value FROM memories WHERE key = ? AND status = 'active' LIMIT 1;",
                    (key,),
                )
            row = cursor.fetchone()
            return row["value"] if row else None
        except Exception as e:
            print(f"[Memory] Error querying memory: {e}")
            return None
        finally:
            conn.close()


def search_memories(query: str, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Search active stored memories by keyword across category, key, value, and details."""
    like_q = f"%{query.strip().lower()}%"
    with _db_lock:
        conn = _get_connection(db_path)
        try:
            cursor = conn.execute("""
                SELECT id, category, key, value, details, source, created_at, updated_at
                FROM memories
                WHERE status = 'active'
                  AND (lower(category) LIKE ? OR lower(key) LIKE ? OR lower(value) LIKE ? OR lower(details) LIKE ?)
                ORDER BY updated_at DESC;
            """, (like_q, like_q, like_q, like_q))
            return [dict(row) for row in cursor.fetchall()]
        except Exception as e:
            print(f"[Memory] Search error: {e}")
            return []
        finally:
            conn.close()


def list_all_memories(category: Optional[str] = None, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """List all active stored memories, optionally filtered by category."""
    with _db_lock:
        conn = _get_connection(db_path)
        try:
            if category:
                cursor = conn.execute(
                    "SELECT id, category, key, value, details, source, created_at, updated_at "
                    "FROM memories WHERE status = 'active' AND category = ? ORDER BY key ASC;",
                    (category.strip().lower(),),
                )
            else:
                cursor = conn.execute(
                    "SELECT id, category, key, value, details, source, created_at, updated_at "
                    "FROM memories WHERE status = 'active' ORDER BY category ASC, key ASC;"
                )
            return [dict(row) for row in cursor.fetchall()]
        except Exception as e:
            print(f"[Memory] List error: {e}")
            return []
        finally:
            conn.close()


def delete_memory(key: str, category: Optional[str] = None, reason: str = "user_forget", db_path: Optional[str] = None) -> bool:
    """Delete an active memory record by key or key+category and log provenance."""
    key = key.strip().lower()
    now_str = datetime.now().isoformat()
    with _db_lock:
        conn = _get_connection(db_path)
        try:
            with conn:
                if category:
                    rows = conn.execute(
                        "SELECT id, category, key, value FROM memories WHERE key = ? AND category = ? AND status = 'active';",
                        (key, category.strip().lower()),
                    ).fetchall()
                    cursor = conn.execute(
                        "DELETE FROM memories WHERE key = ? AND category = ?;",
                        (key, category.strip().lower()),
                    )
                else:
                    rows = conn.execute(
                        "SELECT id, category, key, value FROM memories WHERE key = ? AND status = 'active';",
                        (key,),
                    ).fetchall()
                    cursor = conn.execute("DELETE FROM memories WHERE key = ?;", (key,))
                for r in rows:
                    conn.execute("""
                        INSERT INTO memory_history (memory_id, category, key, old_value, new_value, change_type, reason, changed_at)
                        VALUES (?, ?, ?, ?, '', 'deleted', ?, ?);
                    """, (r["id"], r["category"], r["key"], r["value"], reason, now_str))
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[Memory] Delete error: {e}")
            return False
        finally:
            conn.close()


def clear_all_memories(reason: str = "user_clear_all", db_path: Optional[str] = None) -> int:
    """Delete all structured memories (preserving conversation_turns) and log to history."""
    now_str = datetime.now().isoformat()
    with _db_lock:
        conn = _get_connection(db_path)
        try:
            with conn:
                rows = conn.execute("SELECT id, category, key, value FROM memories;").fetchall()
                count = len(rows)
                for r in rows:
                    conn.execute("""
                        INSERT INTO memory_history (memory_id, category, key, old_value, new_value, change_type, reason, changed_at)
                        VALUES (?, ?, ?, ?, '', 'deleted', ?, ?);
                    """, (r["id"], r["category"], r["key"], r["value"], reason, now_str))
                conn.execute("DELETE FROM memories;")
                return count
        except Exception as e:
            print(f"[Memory] Clear all error: {e}")
            return 0
        finally:
            conn.close()


def get_memory_history(limit: int = 20, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Inspect recent memory audit trail."""
    with _db_lock:
        conn = _get_connection(db_path)
        try:
            rows = conn.execute(
                "SELECT category, key, old_value, new_value, change_type, reason, changed_at "
                "FROM memory_history ORDER BY id DESC LIMIT ?;",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]
        except Exception:
            return []
        finally:
            conn.close()


def retrieve_relevant_memories(query: str, limit: int = 6, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Retrieve ONLY memories relevant to the given query instead of injecting the whole DB.
    Always considers identity (user_name) if small, plus scored keyword/category matches.
    """
    all_mems = list_all_memories(db_path=db_path)
    if not all_mems:
        return []

    tokens = [
        t for t in re.findall(r"[a-z0-9]+", (query or "").lower())
        if len(t) >= 2 and t not in _STOPWORDS
    ]
    q_lower = (query or "").lower()

    category_boosts = set()
    if any(w in q_lower for w in ("project", "developing", "building", "vision", "app", "version", "python")):
        category_boosts.add("project")
    if any(w in q_lower for w in ("prefer", "style", "explain", "example", "java", "python", "code", "format")):
        category_boosts.add("preference")
    if any(w in q_lower for w in ("learn", "study", "studying", "course", "topic")):
        category_boosts.add("learning")
    if any(w in q_lower for w in ("name", "who am i", "call me", "birthday", "city", "hometown", "age")):
        category_boosts.add("personal")
    if any(w in q_lower for w in ("father", "dad", "mother", "mom", "brother", "sister", "family", "wife", "husband", "son", "daughter")):
        category_boosts.add("family")

    scored: List[Tuple[float, Dict[str, Any]]] = []
    for m in all_mems:
        score = 0.0
        cat = m["category"].lower()
        key_txt = m["key"].lower().replace("_", " ")
        val_txt = m["value"].lower()
        det_txt = (m.get("details") or "").lower()
        combined = f"{cat} {key_txt} {val_txt} {det_txt}"

        if cat == "personal" and m["key"] == "user_name":
            score += 1.5  # lightweight identity grounding
        if cat in category_boosts:
            score += 2.0

        for tok in tokens:
            if tok in key_txt:
                score += 3.0
            if tok in val_txt:
                score += 2.5
            if tok in det_txt:
                score += 1.5
            if tok == cat:
                score += 1.5

        if score > 0:
            scored.append((score, m))

    scored.sort(key=lambda item: (-item[0], item[1].get("updated_at", "")))
    return [m for _, m in scored[:limit]]


def build_memory_context_prompt(query: str = "", limit: int = 6, db_path: Optional[str] = None) -> str:
    """
    Format relevant permanent memories into a concise context block for LLM system prompt injection.
    """
    memories = retrieve_relevant_memories(query, limit=limit, db_path=db_path) if query else list_all_memories(db_path=db_path)[:limit]
    if not memories:
        return ""

    lines = ["\n[RELEVANT PERMANENT USER KNOWLEDGE & PREFERENCES]"]
    for m in memories:
        cat = m["category"].capitalize()
        k = m["key"].replace("_", " ")
        v = m["value"]
        lines.append(f"- {cat} ({k}): {v}")
    lines.append("[END PERMANENT KNOWLEDGE]\n")
    return "\n".join(lines)


def append_conversation_turn(role: str, content: str, input_method: str = "voice", intent: str = "", db_path: Optional[str] = None):
    """Record a user query or assistant reply into SQLite conversation history."""
    if not content:
        return
    with _db_lock:
        conn = _get_connection(db_path)
        try:
            with conn:
                conn.execute("""
                    INSERT INTO conversation_turns (role, content, input_method, intent)
                    VALUES (?, ?, ?, ?);
                """, (role, content.strip(), input_method, intent))
        except Exception as e:
            print(f"[Memory] Failed to record conversation turn: {e}")
        finally:
            conn.close()


def get_recent_turns(limit: int = 8, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Retrieve the last N turns for short-term contextual continuity."""
    with _db_lock:
        conn = _get_connection(db_path)
        try:
            cursor = conn.execute("""
                SELECT role, content, input_method, intent, timestamp
                FROM conversation_turns
                ORDER BY id DESC
                LIMIT ?;
            """, (limit,))
            rows = cursor.fetchall()
            return [dict(r) for r in reversed(rows)]
        except Exception as e:
            print(f"[Memory] History query error: {e}")
            return []
        finally:
            conn.close()


def backup_memory_stores(
    json_path: Optional[str] = None,
    db_path: Optional[str] = None,
    backup_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Create timestamped, integrity-verified backups of SQLite DB and legacy JSON before migration."""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    bdir = backup_dir or os.path.join(DATA_DIR, "backups", f"backup_{ts}")
    os.makedirs(bdir, exist_ok=True)
    result: Dict[str, Any] = {"backup_dir": bdir, "files": {}, "verified": True}

    src_db = db_path or DB_PATH
    if os.path.isfile(src_db):
        dst_db = os.path.join(bdir, os.path.basename(src_db))
        shutil.copy2(src_db, dst_db)
        conn = sqlite3.connect(dst_db)
        try:
            chk = conn.execute("PRAGMA integrity_check;").fetchone()
            ok = bool(chk and chk[0] == "ok")
        finally:
            conn.close()
        result["files"]["sqlite"] = {"path": dst_db, "ok": ok}
        if not ok:
            result["verified"] = False

    src_json = json_path or os.path.join(DATA_DIR, "memory.json")
    if os.path.isfile(src_json):
        dst_json = os.path.join(bdir, os.path.basename(src_json))
        shutil.copy2(src_json, dst_json)
        try:
            with open(dst_json, "r", encoding="utf-8") as f:
                json.load(f)
            ok = True
        except Exception:
            ok = False
        result["files"]["json"] = {"path": dst_json, "ok": ok}
        if not ok:
            result["verified"] = False

    return result


def migrate_json_to_sqlite(
    json_path: Optional[str] = None,
    db_path: Optional[str] = None,
    create_backup: bool = True,
) -> Dict[str, Any]:
    """
    Idempotent, non-destructive migration from legacy JSON into authoritative SQLite.
    Preserves original JSON files untouched.
    """
    src_json = json_path or os.path.join(DATA_DIR, "memory.json")
    summary: Dict[str, Any] = {"migrated": 0, "skipped_duplicates": 0, "backup": None}

    if create_backup:
        summary["backup"] = backup_memory_stores(json_path=src_json, db_path=db_path)

    if not os.path.isfile(src_json):
        return summary

    try:
        with open(src_json, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        summary["error"] = f"Failed reading JSON: {e}"
        return summary

    name = str(data.get("name", "")).strip()
    if name:
        ok, act = save_memory_detailed("personal", "user_name", name, source="migrated", reason="json_migration", db_path=db_path)
        if ok and act in ("created", "updated"):
            summary["migrated"] += 1
        elif ok:
            summary["skipped_duplicates"] += 1

    for idx, note in enumerate(data.get("notes", []), start=1):
        ntxt = str(note).strip()
        if not ntxt:
            continue
        is_proj = ntxt.lower().startswith("[project]")
        cat = "project" if is_proj else "note"
        clean_val = ntxt[len("[project]"):].strip() if is_proj else ntxt
        key = f"migrated_{cat}_{abs(hash(_normalize_text(clean_val))) % 1000000}"
        ok, act = save_memory_detailed(cat, key, clean_val, source="migrated", reason="json_migration", db_path=db_path)
        if ok and act in ("created", "updated"):
            summary["migrated"] += 1
        elif ok:
            summary["skipped_duplicates"] += 1

    return summary


# Ensure DB tables exist on import
init_memory_db()
