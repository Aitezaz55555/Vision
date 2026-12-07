"""
VISION AI - File and Folder Management Module
Supports voice-based navigation for Windows folders, safe local file searching,
directory listing, and strict safety boundaries preventing unauthorized modifications.
"""

import os
import sys
from typing import Tuple, Optional, List, Dict


# Common Windows user directories
STANDARD_FOLDERS: Dict[str, str] = {
    "downloads": os.path.expanduser("~/Downloads"),
    "documents": os.path.expanduser("~/Documents"),
    "desktop": os.path.expanduser("~/Desktop"),
    "pictures": os.path.expanduser("~/Pictures"),
    "videos": os.path.expanduser("~/Videos"),
    "music": os.path.expanduser("~/Music"),
}

# Restricted system roots that should never be searched or modified by voice
FORBIDDEN_ROOTS = [
    os.environ.get("SystemRoot", r"C:\Windows").lower(),
    os.environ.get("ProgramFiles", r"C:\Program Files").lower(),
    os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)").lower(),
]


def is_path_safe(target_path: str) -> bool:
    """Ensures a path is canonicalized, free of traversal/namespace escapes, and outside system roots."""
    from modules.security import validate_safe_windows_path
    ok, _ = validate_safe_windows_path(target_path)
    return ok


def open_folder(folder_name: str) -> Tuple[bool, str, Optional[str]]:
    """
    Opens standard user folders or searches for folder by name.
    Returns (success: bool, spoken_reply: str, resolved_path: Optional[str]).
    """
    import subprocess
    key = folder_name.lower().strip()
    for filler in ("my", "the", "folder", "directory"):
        key = key.replace(filler, "").strip()

    def _safe_open(p: str):
        norm = os.path.normpath(os.path.abspath(p))
        if sys.platform.startswith("win"):
            try:
                os.startfile(norm)
            except Exception:
                try:
                    subprocess.Popen(["explorer.exe", norm])
                except Exception as e:
                    print(f"[FileModule] Explorer launch error: {e}")
        elif sys.platform == "darwin":
            subprocess.run(["open", norm])
        else:
            subprocess.run(["xdg-open", norm])

    PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    # Check project / workspace folder
    if key in ("project", "workspace", "code", "root", "vision", "source"):
        _safe_open(PROJECT_DIR)
        return True, "Opening your project folder.", PROJECT_DIR

    # Check standard folders
    if key in STANDARD_FOLDERS:
        path = STANDARD_FOLDERS[key]
        if os.path.isdir(path):
            _safe_open(path)
            return True, f"Opening your {key.title()} folder.", path

    # Search in user directories
    search_roots = [
        os.path.expanduser("~/Downloads"),
        os.path.expanduser("~/Documents"),
        os.path.expanduser("~/Desktop"),
        os.path.expanduser("~"),
    ]
    for root in search_roots:
        if not os.path.isdir(root):
            continue
        try:
            for entry in os.scandir(root):
                if entry.is_dir() and key in entry.name.lower():
                    if is_path_safe(entry.path):
                        _safe_open(entry.path)
                        return True, f"Opening folder {entry.name}.", entry.path
        except Exception:
            continue

    return False, f"Sorry Sir, I could not find a folder named {folder_name}.", None


def list_files_in_folder(folder_name: str, max_items: int = 8) -> Tuple[bool, str, List[str]]:
    """
    Lists files inside a specified standard or user directory.
    """
    key = folder_name.lower().strip()
    for filler in ("my", "the", "folder", "directory", "in"):
        key = key.replace(filler, "").strip()

    target_dir = STANDARD_FOLDERS.get(key)
    if not target_dir or not os.path.isdir(target_dir):
        # Fallback to search
        for root in (os.path.expanduser("~/Desktop"), os.path.expanduser("~/Documents"), os.path.expanduser("~/Downloads")):
            candidate = os.path.join(root, key)
            if os.path.isdir(candidate):
                target_dir = candidate
                break

    if not target_dir or not os.path.isdir(target_dir):
        return False, f"Could not find the {folder_name} folder.", []

    try:
        entries = [e.name for e in os.scandir(target_dir) if not e.name.startswith((".", "$"))]
        total = len(entries)
        sample = entries[:max_items]

        if total == 0:
            return True, f"The {key.title()} folder is currently empty.", []

        summary = f"Found {total} items in {key.title()}. Recent files include {', '.join(sample[:3])}."
        print(f"\n[Folder Contents - {target_dir}] ({total} items):")
        for idx, item in enumerate(sample, 1):
            print(f"  {idx}. {item}")
        if total > max_items:
            print(f"  ... and {total - max_items} more items.")

        return True, summary, sample
    except Exception as e:
        print(f"[FileManager] Directory listing error: {e}")
        return False, f"Could not read contents of {folder_name}.", []


def search_and_open_file(filename_query: str) -> Tuple[bool, str, Optional[str]]:
    """
    Searches for a file by name in allowed user directories and opens it.
    """
    q = filename_query.lower().strip()
    if not q:
        return False, "Please tell me the file name.", None

    search_roots = [
        os.path.expanduser("~/Desktop"),
        os.path.expanduser("~/Downloads"),
        os.path.expanduser("~/Documents"),
    ]

    for root in search_roots:
        if not os.path.isdir(root):
            continue
        try:
            for dirpath, _, filenames in os.walk(root):
                for f in filenames:
                    if q in f.lower():
                        full_path = os.path.join(dirpath, f)
                        if is_path_safe(full_path):
                            if sys.platform.startswith("win"):
                                os.startfile(full_path)
                            return True, f"Opening file {f}.", full_path
        except Exception:
            continue

    return False, f"I could not locate a file matching {filename_query}.", None


def find_files_matching(query: str) -> Tuple[bool, str, Optional[str]]:
    """
    Intelligently searches for notes, documents, and files matching keywords.
    E.g. 'dbms notes' searches for files containing 'dbms' or 'notes'.
    Opens the file upon discovery.
    """
    raw_q = query.lower().strip()
    for filler in ("my", "the", "find", "search", "notes", "note", "files", "file", "documents", "document"):
        raw_q = raw_q.replace(filler, "").strip()

    search_term = raw_q if len(raw_q) >= 2 else query.lower().strip()
    search_roots = [
        os.path.expanduser("~/Documents"),
        os.path.expanduser("~/Downloads"),
        os.path.expanduser("~/Desktop"),
        os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ]

    for root in search_roots:
        if not os.path.isdir(root):
            continue
        try:
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d.lower() not in (".git", ".venv", "venv", "node_modules", "__pycache__")]
                for f in filenames:
                    f_low = f.lower()
                    if search_term in f_low or (query.lower() in f_low):
                        full_path = os.path.join(dirpath, f)
                        if is_path_safe(full_path):
                            if sys.platform.startswith("win"):
                                try:
                                    os.startfile(full_path)
                                except Exception:
                                    pass
                            folder_name = os.path.basename(dirpath)
                            return True, f"Found your file {f} in {folder_name} and opened it for you Sir.", full_path
        except PermissionError:
            continue
        except Exception:
            continue

    return False, f"Sir, I could not find any notes or documents matching '{query}' in your Desktop, Documents, or Downloads folders.", None


def create_safe_folder(folder_name: str, location: str = "desktop") -> Tuple[bool, str, Optional[str]]:
    """
    Create a folder safely in a standard user directory (Desktop, Documents, Downloads, or project).
    Blocks forbidden system paths and handles permission errors gracefully.
    """
    clean_name = (folder_name or "").strip().strip("\\/\"'")
    if not clean_name or any(ch in clean_name for ch in '<>:"|?*') or ".." in clean_name:
        return False, "Please provide a valid folder name without special path characters, Sir.", None

    base_dir = STANDARD_FOLDERS.get(location.lower().strip(), STANDARD_FOLDERS["desktop"])
    if location.lower().strip() in ("project", "workspace"):
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    target_path = os.path.abspath(os.path.join(base_dir, clean_name))
    from modules.security import validate_safe_windows_path
    ok_p, p_msg = validate_safe_windows_path(target_path, allowed_roots=(base_dir,))
    if not ok_p:
        return False, p_msg, None

    if os.path.exists(target_path):
        return True, f"The folder {clean_name} already exists.", target_path

    try:
        os.makedirs(target_path, exist_ok=False)
        return True, f"Created folder {clean_name} in {os.path.basename(base_dir)}.", target_path
    except PermissionError:
        return False, f"Permission denied while creating folder {clean_name}.", None
    except Exception as e:
        return False, f"Could not create folder {clean_name}: {e}", None


def get_recently_modified_files(folder: str = "project", limit: int = 5) -> Tuple[bool, str, List[str]]:
    """Return the most recently modified files in a safe user or project directory."""
    key = (folder or "project").lower().strip()
    if key in ("project", "workspace", "vision", ""):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    elif key in STANDARD_FOLDERS:
        root = STANDARD_FOLDERS[key]
    elif os.path.isdir(folder):
        root = folder
    else:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    if not is_path_safe(root) or not os.path.isdir(root):
        return False, "Cannot inspect that directory.", []

    entries: List[Tuple[float, str]] = []
    try:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d.lower() not in (".git", ".venv", "venv", "node_modules", "__pycache__", "backups")]
            for f in filenames:
                fp = os.path.join(dirpath, f)
                try:
                    entries.append((os.path.getmtime(fp), os.path.relpath(fp, root)))
                except OSError:
                    continue
    except PermissionError:
        return False, "Permission denied while reading folder.", []

    entries.sort(key=lambda x: x[0], reverse=True)
    top = [rel for _, rel in entries[:max(1, limit)]]
    if not top:
        return True, "No files found in that folder.", []
    return True, f"Recently modified files: {', '.join(top)}.", top


def summarize_local_document(doc_query: str, summarizer_func=None) -> Tuple[bool, str]:
    """
    Finds a local document (PDF, TXT, MD) and extracts text to generate a spoken summary.
    """
    search_roots = [
        os.path.expanduser("~/Downloads"),
        os.path.expanduser("~/Documents"),
        os.path.expanduser("~/Desktop"),
        os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ]
    target_path = None
    target_name = ""

    # Find the requested file or the most recently modified document
    for root in search_roots:
        if not os.path.isdir(root):
            continue
        try:
            for dirpath, _, filenames in os.walk(root):
                for f in filenames:
                    if f.lower().endswith((".pdf", ".txt", ".md", ".docx")):
                        if not doc_query or doc_query.lower() in f.lower() or "pdf" in doc_query.lower():
                            target_path = os.path.join(dirpath, f)
                            target_name = f
                            break
                if target_path:
                    break
        except Exception:
            pass
        if target_path:
            break

    if not target_path or not os.path.isfile(target_path):
        return False, "Sir, I could not find a relevant PDF or document to summarize."

    extracted_text = ""
    try:
        if target_path.lower().endswith((".txt", ".md")):
            with open(target_path, "r", encoding="utf-8", errors="ignore") as f:
                extracted_text = f.read(2500)
        elif target_path.lower().endswith(".pdf"):
            # Attempt to extract text from PDF using pypdf if available, else basic read
            try:
                import pypdf
                reader = pypdf.PdfReader(target_path)
                pages_text = [page.extract_text() or "" for page in reader.pages[:3]]
                extracted_text = "\n".join(pages_text)[:2500]
            except Exception:
                extracted_text = f"Document title: {target_name}. File located at {target_path}."
    except Exception as e:
        print(f"[DocumentIntelligence] Extraction notice: {e}")

    if extracted_text and summarizer_func is not None:
        try:
            prompt = f"Please summarize this document concisely in 2 to 3 natural spoken sentences:\n{extracted_text}"
            summary = summarizer_func(prompt)
            if summary:
                return True, f"Here is a summary of {target_name}: {summary}"
        except Exception:
            pass

    return True, f"Found {target_name}. It contains approximately {len(extracted_text.split())} words covering key notes and study material."
