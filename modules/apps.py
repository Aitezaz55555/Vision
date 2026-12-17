"""
VISION AI - Windows Application Control Module
Manages dynamic discovery, launching, closing, and window control of Windows applications.
Supports Start Menu shortcuts, Windows App Paths registry, standard PATH binaries,
registered UWP protocol activations, official Web fallbacks, and application caching.
"""

import json
import os
import shutil
import subprocess
import sys
import time
import webbrowser
import winreg
from typing import Optional, Dict, Tuple, List, Any
import psutil

from modules.action_result import ActionResult, ActionStatus, make_action_result


# Canonical aliases mapping user spoken names to app keys
APP_ALIASES: Dict[str, List[str]] = {
    "chrome": ["google chrome", "chrome", "crome", "google browser", "google"],
    "vscode": ["vs code", "vscode", "visual studio code", "code editor", "coding editor",
               "my coding editor", "start coding", "code"],
    "whatsapp": ["whatsapp", "whatsapp desktop", "what's app", "whats app", "watsapp",
                 "take me to whatsapp", "open whatsapp"],
    "chatgpt": ["chatgpt", "chat gpt", "chatgpt desktop", "open ai", "openai", "gpt"],
    "notepad": ["notepad", "text editor", "note pad"],
    "calculator": ["calculator", "calc", "calculate", "calci"],
    "explorer": ["file explorer", "explorer", "my files", "files", "windows explorer", "my computer"],
    "edge": ["microsoft edge", "edge", "ms edge", "edge browser", "default browser"],
    "firefox": ["firefox", "mozilla firefox", "mozilla"],
    "opera": ["opera", "opera gx", "opera browser"],
    "taskmgr": ["task manager", "taskmgr", "task monitor", "processes", "system monitor"],
    "settings": ["settings", "windows settings", "system settings", "control panel"],
    "cmd": ["command prompt", "terminal", "cmd", "cmd prompt"],
    "powershell": ["powershell", "power shell", "ps"],
    "word": ["word", "ms word", "microsoft word"],
    "excel": ["excel", "ms excel", "microsoft excel"],
    "powerpoint": ["powerpoint", "power point", "ppt", "ms powerpoint"],
    "paint": ["paint", "ms paint", "drawing"],
    "spotify": ["spotify", "spotify music", "music app", "music player"],
    "discord": ["discord"],
    "snippingtool": ["snipping tool", "snip", "screen capture tool"],
    "camera": ["camera", "webcam"],
}

# Known process image names for closing applications gracefully
APP_PROCESS_MAP: Dict[str, List[str]] = {
    "chrome": ["chrome.exe"],
    "vscode": ["Code.exe"],
    "whatsapp": ["WhatsApp.exe"],
    "chatgpt": ["ChatGPT.exe"],
    "notepad": ["Notepad.exe", "notepad.exe"],
    "calculator": ["CalculatorApp.exe", "calc.exe", "Calculator.exe"],
    "explorer": ["explorer.exe"],
    "edge": ["msedge.exe"],
    "firefox": ["firefox.exe"],
    "opera": ["opera.exe"],
    "taskmgr": ["Taskmgr.exe", "taskmgr.exe"],
    "cmd": ["cmd.exe"],
    "powershell": ["powershell.exe", "pwsh.exe"],
    "word": ["WINWORD.EXE", "winword.exe"],
    "excel": ["EXCEL.EXE", "excel.exe"],
    "powerpoint": ["POWERPNT.EXE", "powerpnt.exe"],
    "paint": ["mspaint.exe"],
    "spotify": ["Spotify.exe"],
    "discord": ["Discord.exe"],
}

# Direct UWP/Windows protocol schemes or system executables
BUILTIN_COMMANDS: Dict[str, str] = {
    "calculator": "calc.exe",
    "notepad": "notepad.exe",
    "explorer": "explorer.exe",
    "taskmgr": "taskmgr.exe",
    "settings": "ms-settings:",
    "cmd": "cmd.exe",
    "powershell": "powershell.exe",
    "paint": "mspaint.exe",
    "snippingtool": "snippingtool.exe",
    "camera": "microsoft.windows.camera:",
}

# Registered Windows URI protocols for store/packaged desktop apps
APP_PROTOCOLS: Dict[str, str] = {
    "whatsapp": "whatsapp:",
    "chatgpt": "chatgpt:",
    "spotify": "spotify:",
    "settings": "ms-settings:",
    "camera": "microsoft.windows.camera:",
    "calculator": "calc:",
}

# Official web fallbacks when desktop application is not installed
WEB_FALLBACKS: Dict[str, Tuple[str, str]] = {
    "whatsapp": ("https://web.whatsapp.com", "WhatsApp Web"),
    "chatgpt": ("https://chatgpt.com", "ChatGPT"),
    "spotify": ("https://open.spotify.com", "Spotify Web Player"),
    "discord": ("https://discord.com/app", "Discord"),
}

CACHE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "app_cache.json")
_cached_app_paths: Optional[Dict[str, str]] = None


def normalize_app_name(raw_name: str) -> str:
    """Normalize user spoken phrase to identify canonical application key."""
    cleaned = raw_name.lower().strip()
    for filler in ("open", "launch", "start", "run", "close", "kill", "exit", "stop",
                   "please", "the", "my", "take me to", "take me", "desktop"):
        if cleaned.startswith(filler + " "):
            cleaned = cleaned[len(filler) + 1:].strip()
        if cleaned.endswith(" " + filler):
            cleaned = cleaned[:-len(filler) - 1].strip()

    if not cleaned:
        return ""

    # Exact match in canonical keys
    if cleaned in APP_ALIASES:
        return cleaned

    # Check aliases
    for canonical, aliases in APP_ALIASES.items():
        if cleaned == canonical or cleaned in aliases:
            return canonical
        for alias in aliases:
            if alias in cleaned or (len(cleaned) >= 2 and cleaned in alias):
                return canonical

    return cleaned


def is_protocol_registered(protocol_name: str) -> bool:
    """
    Checks whether a URI protocol scheme (e.g. 'whatsapp', 'chatgpt') has an actual
    registered launch handler in Windows Registry (not just an empty protocol key).
    """
    if not sys.platform.startswith("win"):
        return False
    proto = protocol_name.rstrip(":")
    for root_key in (winreg.HKEY_CLASSES_ROOT, winreg.HKEY_CURRENT_USER):
        sub = proto if root_key == winreg.HKEY_CLASSES_ROOT else rf"Software\Classes\{proto}"
        try:
            with winreg.OpenKey(root_key, sub) as base_key:
                # 1. Classic shell\open\command handler
                try:
                    with winreg.OpenKey(base_key, r"shell\open\command") as cmd_key:
                        val, _ = winreg.QueryValueEx(cmd_key, "")
                        if str(val or "").strip():
                            return True
                except Exception:
                    pass
                # 2. COM DelegateExecute handler
                try:
                    with winreg.OpenKey(base_key, r"shell\open\DropTarget"):
                        return True
                except Exception:
                    pass
                try:
                    with winreg.OpenKey(base_key, r"shell\open\command") as cmd_key:
                        de, _ = winreg.QueryValueEx(cmd_key, "DelegateExecute")
                        if str(de or "").strip():
                            return True
                except Exception:
                    pass
                # 3. UWP / Packaged Application handler
                try:
                    with winreg.OpenKey(base_key, "Application") as app_key:
                        for attr in ("AppUserModelID", "ActivatableClassId"):
                            try:
                                aval, _ = winreg.QueryValueEx(app_key, attr)
                                if str(aval or "").strip():
                                    return True
                            except Exception:
                                pass
                except Exception:
                    pass
        except Exception:
            pass
    return False


def scan_start_apps(timeout: float = 4.0) -> Dict[str, str]:
    """
    Discover Windows 11 packaged / Store / Start apps (MSIX & AUMID) via Get-StartApps.
    Maps lowercase app names to 'shell:AppsFolder\\<AppID>'.
    """
    apps: Dict[str, str] = {}
    if not sys.platform.startswith("win"):
        return apps
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress"],
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=creationflags,
        )
        if res.returncode != 0 or not (res.stdout or "").strip():
            return apps
        parsed = json.loads(res.stdout.strip())
        items = parsed if isinstance(parsed, list) else ([parsed] if isinstance(parsed, dict) else [])
        for it in items:
            if not isinstance(it, dict):
                continue
            name = str(it.get("Name") or "").strip().lower()
            appid = str(it.get("AppID") or "").strip()
            if name and appid:
                apps[name] = f"shell:AppsFolder\\{appid}"
    except Exception as e:
        print(f"[AppManager] StartApps scan notice: {e}")
    return apps


def get_app_paths_registry() -> Dict[str, str]:
    """Dynamically scan Windows App Paths registry entries (HKCU & HKLM)."""
    registered = {}
    if not sys.platform.startswith("win"):
        return registered

    for root_key in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root_key, r"Software\Microsoft\Windows\CurrentVersion\App Paths") as key:
                count = winreg.QueryInfoKey(key)[0]
                for i in range(count):
                    try:
                        subkey_name = winreg.EnumKey(key, i)
                        with winreg.OpenKey(key, subkey_name) as subkey:
                            exe_path, _ = winreg.QueryValueEx(subkey, "")
                            clean = subkey_name.lower().replace(".exe", "")
                            registered[clean] = os.path.expandvars(exe_path)
                    except Exception:
                        pass
        except Exception:
            pass
    return registered


def scan_start_menu_shortcuts() -> Dict[str, str]:
    """Scan Start Menu directories for .lnk shortcuts."""
    shortcuts = {}
    if not sys.platform.startswith("win"):
        return shortcuts

    roots = [
        os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs"),
        os.path.expandvars(r"%ProgramData%\Microsoft\Windows\Start Menu\Programs"),
    ]
    for r in roots:
        if not os.path.isdir(r):
            continue
        try:
            for root, _, files in os.walk(r):
                for f in files:
                    if f.lower().endswith(".lnk"):
                        name = f[:-4].lower().strip()
                        shortcuts[name] = os.path.join(root, f)
        except Exception:
            pass
    return shortcuts


def refresh_app_cache() -> Dict[str, str]:
    """Re-scans system for installed applications and persists to disk cache."""
    global _cached_app_paths
    cache: Dict[str, str] = {}

    # 1. Start Menu shortcuts
    shortcuts = scan_start_menu_shortcuts()
    cache.update(shortcuts)

    # 2. Windows 11 StartApps / MSIX shell:AppsFolder entries
    start_apps = scan_start_apps()
    for k, v in start_apps.items():
        cache.setdefault(k, v)

    # 3. Registry App Paths
    reg = get_app_paths_registry()
    cache.update(reg)

    _cached_app_paths = cache
    try:
        os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
        with open(CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(cache, f, indent=2)
    except Exception as e:
        print(f"[AppManager] Warning writing cache: {e}")

    return cache


def get_cached_apps() -> Dict[str, str]:
    """Returns in-memory or loaded disk cache of discovered applications."""
    global _cached_app_paths
    if _cached_app_paths is not None:
        return _cached_app_paths

    if os.path.isfile(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                _cached_app_paths = json.load(f)
                return _cached_app_paths
        except Exception:
            pass

    return refresh_app_cache()


def _find_start_app_target(app_key: str, cached: Dict[str, str]) -> Optional[str]:
    """Match a canonical app_key against cached/live shell:AppsFolder entries."""
    search_names = [app_key] + APP_ALIASES.get(app_key, [])
    # Exact match first
    for name in search_names:
        val = cached.get(name.lower())
        if val and val.startswith("shell:AppsFolder\\"):
            return val
    # Prefix/substring match (e.g. 'chatgpt classic' or 'whatsapp beta')
    for cname, val in cached.items():
        if not isinstance(val, str) or not val.startswith("shell:AppsFolder\\"):
            continue
        for name in search_names:
            nl = name.lower()
            if nl == cname or cname.startswith(nl + " ") or nl in cname:
                return val
    return None


def find_application_path(app_key: str) -> Optional[str]:
    """
    Locates an application executable using multi-tier discovery:
    1. Built-in system command/protocol
    2. Common direct GUI executable candidates (preferring Code.exe over code.cmd)
    3. Windows 11 MSIX / StartApps (shell:AppsFolder\\<AppID>)
    4. Validated Windows URI protocol (e.g. whatsapp:, chatgpt:)
    5. Cached / live registry App Paths & Start Menu shortcuts
    6. Windows PATH resolution
    """
    # 1. Built-in command or protocol
    if app_key in BUILTIN_COMMANDS:
        return BUILTIN_COMMANDS[app_key]

    # 2. Common direct binary candidates (prefer native .exe over .cmd/.bat shims)
    direct_candidates = {
        "vscode": [
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe"),
            os.path.expandvars(r"%ProgramFiles%\Microsoft VS Code\Code.exe"),
            "Code.exe",
            "code.cmd",
        ],
        "chrome": [
            os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
            "chrome.exe",
        ],
        "edge": [
            os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
            os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
            "msedge.exe",
        ],
        "whatsapp": [
            os.path.expandvars(r"%LOCALAPPDATA%\WhatsApp\WhatsApp.exe"),
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\WhatsApp\WhatsApp.exe"),
            "WhatsApp.exe",
        ],
        "chatgpt": [
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\ChatGPT\ChatGPT.exe"),
            "ChatGPT.exe",
        ],
        "spotify": [
            os.path.expandvars(r"%APPDATA%\Spotify\Spotify.exe"),
            "Spotify.exe",
        ],
        "discord": [
            os.path.expandvars(r"%LOCALAPPDATA%\Discord\Update.exe"),
        ],
    }
    if app_key in direct_candidates:
        for c in direct_candidates[app_key]:
            found = shutil.which(c) if not os.path.isabs(c) else c
            if found and (os.path.isfile(found) or shutil.which(found)):
                return found

    # 3. Cached or live Windows 11 MSIX / StartApps (shell:AppsFolder)
    cached = get_cached_apps()
    apps_folder_target = _find_start_app_target(app_key, cached)
    if apps_folder_target:
        return apps_folder_target

    # 4. Validated Windows URI protocol (only when an actual handler is registered)
    if app_key in APP_PROTOCOLS:
        proto = APP_PROTOCOLS[app_key]
        if is_protocol_registered(proto):
            return proto

    # 5. Search cached apps (shortcuts and App Paths)
    if app_key in cached and (os.path.exists(cached[app_key]) or cached[app_key].endswith(":")):
        return cached[app_key]

    for name, path in cached.items():
        if app_key in name or name in app_key:
            if isinstance(path, str) and (os.path.exists(path) or path.startswith("shell:AppsFolder\\")):
                return path

    # 6. PATH resolution
    which_res = shutil.which(app_key)
    if which_res:
        return which_res

    return None


DEFAULT_APP_VERIFY_TIMEOUT = 2.5
DEFAULT_MSIX_VERIFY_TIMEOUT = 4.0


def _target_match_hints(app_key: str, target: str) -> Tuple[set, List[str]]:
    """Build expected process image names and window title/process search terms."""
    proc_targets = {t.lower() for t in APP_PROCESS_MAP.get(app_key, [])}
    if target and not target.endswith(":") and not target.startswith("shell:"):
        base = os.path.basename(target).lower()
        if base.endswith(".exe"):
            proc_targets.add(base)

    title_terms = [app_key] + APP_ALIASES.get(app_key, [])[:3]
    if target and target.startswith("shell:AppsFolder\\"):
        aumid = target[len("shell:AppsFolder\\"):]
        pkg_part = aumid.split("!")[0].split("_")[0].lower()
        for tok in pkg_part.replace("-", ".").split("."):
            if len(tok) >= 4 and tok not in ("microsoft", "windows", "desktop", "classic", "app"):
                title_terms.append(tok)
                proc_targets.add(f"{tok}.exe")

    dedup_terms = []
    seen = set()
    for t in title_terms:
        tl = t.lower().strip()
        if tl and tl not in seen:
            seen.add(tl)
            dedup_terms.append(tl)
    return proc_targets, dedup_terms


def _snapshot_target_presence(app_key: str, target: str) -> Dict[str, Any]:
    """Capture a baseline snapshot of matching PIDs and HWNDs before launching."""
    proc_targets, title_terms = _target_match_hints(app_key, target)
    pids: Dict[int, str] = {}
    hwnds: Dict[int, Dict[str, Any]] = {}

    try:
        for proc in psutil.process_iter(["pid", "name"]):
            pname = (proc.info.get("name") or "").lower()
            if pname and pname in proc_targets:
                pids[int(proc.info["pid"])] = proc.info["name"]
    except Exception:
        pass

    try:
        from modules.app_automation import list_open_windows
        for w in list_open_windows():
            w_title = (w.get("title") or "").lower()
            w_proc = (w.get("process") or "").lower()
            if w_proc in proc_targets or any(t in w_title or t in w_proc for t in title_terms):
                hwnds[int(w["hwnd"])] = w
    except Exception:
        pass

    return {"pids": pids, "hwnds": hwnds}


def _verify_app_launch(
    app_key: str,
    target: str,
    proc: Optional[Any],
    timeout: float = DEFAULT_APP_VERIFY_TIMEOUT,
    baseline: Optional[Dict[str, Any]] = None,
) -> Tuple[str, Dict[str, Any]]:
    """
    Poll briefly to verify whether a dispatched launch produced a NEW target process or window.
    Never returns COMPLETED solely because Popen is alive, and never mistakes a pre-existing
    process/window for a newly verified launch.
    """
    base = baseline or {"pids": {}, "hwnds": {}}
    base_pids = set(base.get("pids", {}).keys())
    base_hwnds = set(base.get("hwnds", {}).keys())
    is_packaged = target.startswith("shell:AppsFolder\\")
    is_shim = target.lower().endswith((".cmd", ".bat"))

    deadline = time.time() + max(0.2, float(timeout))
    while time.time() <= deadline:
        if proc is not None and not is_packaged and not is_shim:
            rc = proc.poll()
            if rc is not None and rc != 0:
                return ActionStatus.FAILED, {"returncode": rc, "target": target, "stage": "failed"}

        snap = _snapshot_target_presence(app_key, target)
        new_pids = [pid for pid in snap["pids"] if pid not in base_pids]
        new_hwnds = [hwnd for hwnd in snap["hwnds"] if hwnd not in base_hwnds]

        if new_hwnds:
            hwnd = new_hwnds[0]
            w = snap["hwnds"][hwnd]
            return ActionStatus.COMPLETED, {
                "verified_by": "new_window",
                "hwnd": hwnd,
                "pid": w.get("pid"),
                "title": w.get("title"),
                "process": w.get("process"),
                "target": target,
                "stage": "verified",
            }
        if new_pids:
            pid = new_pids[0]
            return ActionStatus.COMPLETED, {
                "verified_by": "new_process",
                "pid": pid,
                "process": snap["pids"][pid],
                "target": target,
                "stage": "verified",
            }
        time.sleep(0.15)

    ev: Dict[str, Any] = {"target": target, "stage": "timed_out", "dispatched": True}
    if proc is not None and getattr(proc, "pid", None):
        ev["dispatch_pid"] = proc.pid
    if base_pids or base_hwnds:
        ev["verified_by"] = "preexisting_only"
        ev["preexisting_pids"] = sorted(base_pids)
        ev["preexisting_hwnds"] = sorted(base_hwnds)
        ev["note"] = "Matching process/window already existed before launch; no new instance verified."
    else:
        ev["verified_by"] = "none"
        ev["note"] = "Dispatched, but no target process or window appeared within timeout."
    return ActionStatus.UNCERTAIN, ev


def launch_application_verified(raw_name: str, verify_timeout: Optional[float] = None) -> ActionResult:
    """
    Launches a Windows application by natural name with explicit lifecycle verification.
    Distinguishes COMPLETED, FAILED, and UNCERTAIN (never claims completion from dispatch alone).
    """
    app_key = normalize_app_name(raw_name)
    if not app_key:
        return make_action_result(
            "open_app", ActionStatus.FAILED, "No application name was provided.", error="empty_target"
        )

    target = find_application_path(app_key)
    display_name = app_key.replace("vscode", "VS Code").replace("chatgpt", "ChatGPT").replace("whatsapp", "WhatsApp").title()

    if not target:
        if app_key in WEB_FALLBACKS:
            web_url, web_name = WEB_FALLBACKS[app_key]
            opened = webbrowser.open(web_url)
            if opened:
                return make_action_result(
                    "open_app",
                    ActionStatus.UNCERTAIN,
                    f"{display_name} desktop app is not installed. Requested {web_name} in your browser.",
                    evidence={"method": "web_fallback", "url": web_url, "stage": "dispatched"},
                    target=app_key,
                )
            return make_action_result(
                "open_app",
                ActionStatus.FAILED,
                f"{display_name} desktop app is not installed and browser fallback failed.",
                error="web_fallback_failed",
                target=app_key,
            )

        return make_action_result(
            "open_app",
            ActionStatus.FAILED,
            f"Sorry Sir, I could not find {display_name} on this computer.",
            error="app_not_found",
            target=None,
        )

    baseline = _snapshot_target_presence(app_key, target)
    eff_timeout = verify_timeout if verify_timeout is not None else (
        DEFAULT_MSIX_VERIFY_TIMEOUT if target.startswith("shell:AppsFolder\\") else DEFAULT_APP_VERIFY_TIMEOUT
    )

    proc = None
    dispatch_method = "popen"
    try:
        if target.startswith("shell:AppsFolder\\"):
            dispatch_method = "apps_folder"
            proc = subprocess.Popen(["explorer.exe", target], shell=False)
        elif target.endswith(":") or target.startswith("ms-settings:") or target.startswith("microsoft.windows.") or target.startswith("calc:"):
            dispatch_method = "protocol"
            os.startfile(target)
        elif target.lower().endswith(".lnk"):
            dispatch_method = "shortcut"
            os.startfile(target)
        elif target.lower().endswith((".cmd", ".bat")):
            dispatch_method = "cmd_shim"
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.Popen(["cmd.exe", "/c", target], shell=False, creationflags=creationflags)
        else:
            dispatch_method = "popen"
            proc = subprocess.Popen([target], shell=False)
    except Exception as e:
        print(f"[AppManager] Launch error for {app_key} ({target}): {e}")
        if app_key in WEB_FALLBACKS:
            web_url, web_name = WEB_FALLBACKS[app_key]
            if webbrowser.open(web_url):
                return make_action_result(
                    "open_app",
                    ActionStatus.UNCERTAIN,
                    f"Could not launch {display_name} desktop app ({e}). Requested {web_name} in your browser instead.",
                    evidence={"method": "web_fallback", "url": web_url, "stage": "dispatched"},
                    error=str(e),
                    target=app_key,
                )
        return make_action_result(
            "open_app",
            ActionStatus.FAILED,
            f"Failed to launch {display_name}: {e}",
            evidence={"method": dispatch_method, "target": target, "stage": "failed"},
            error=str(e),
            target=None,
        )

    status, evidence = _verify_app_launch(app_key, target, proc, timeout=eff_timeout, baseline=baseline)
    evidence["method"] = dispatch_method

    if status == ActionStatus.COMPLETED:
        confirmations = {
            "vscode": "Opened VS Code.",
            "chrome": "Opened Google Chrome.",
            "notepad": "Opened Notepad.",
            "calculator": "Opened Calculator.",
            "explorer": "Opened File Explorer.",
            "edge": "Opened Microsoft Edge.",
            "settings": "Opened Windows Settings.",
            "taskmgr": "Opened Task Manager.",
            "whatsapp": "Opened WhatsApp.",
            "chatgpt": "Opened ChatGPT.",
            "spotify": "Opened Spotify.",
        }
        msg = confirmations.get(app_key, f"Opened {display_name}.")
        return make_action_result("open_app", ActionStatus.COMPLETED, msg, evidence=evidence, target=app_key)

    if status == ActionStatus.FAILED:
        return make_action_result(
            "open_app",
            ActionStatus.FAILED,
            f"Launch failed for {display_name} (process exited with code {evidence.get('returncode')}).",
            evidence=evidence,
            error=f"exit_code_{evidence.get('returncode')}",
            target=None,
        )

    if evidence.get("verified_by") == "preexisting_only":
        uncertain_msg = f"Launch dispatched for {display_name}, and an existing instance was already running, so I could not verify a new window opened."
    else:
        uncertain_msg = f"Launch requested for {display_name}, but I could not verify whether it opened."
    return make_action_result(
        "open_app",
        ActionStatus.UNCERTAIN,
        uncertain_msg,
        evidence=evidence,
        target=app_key,
    )


def launch_application(raw_name: str) -> Tuple[bool, str, Optional[str]]:
    """
    Backward-compatible wrapper around launch_application_verified().
    Returns (success: bool, spoken_reply: str, canonical_key: Optional[str]).
    """
    res = launch_application_verified(raw_name)
    return (res.status == ActionStatus.COMPLETED, res.message, res.target)


def close_application(raw_name: str) -> Tuple[bool, str]:
    """
    Closes a running Windows application gracefully by natural name.
    Returns (success: bool, spoken_reply: str).
    """
    app_key = normalize_app_name(raw_name)
    display_name = app_key.replace("vscode", "VS Code").replace("chatgpt", "ChatGPT").replace("whatsapp", "WhatsApp").title()

    # Get target process names
    proc_targets = APP_PROCESS_MAP.get(app_key, [f"{app_key}.exe"])

    terminated_count = 0
    try:
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                pname = proc.info.get("name") or ""
                if any(t.lower() == pname.lower() for t in proc_targets):
                    proc.terminate()
                    terminated_count += 1
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
    except Exception as e:
        print(f"[AppManager] Process iteration error: {e}")

    if terminated_count > 0:
        return True, f"Closed {display_name}."

    # Try taskkill as fallback
    try:
        for t in proc_targets:
            res = subprocess.run(["taskkill", "/IM", t], capture_output=True, text=True, timeout=3)
            if res.returncode == 0:
                return True, f"Closed {display_name}."
    except Exception:
        pass

    return False, f"{display_name} is not currently running."


def control_window(action: str) -> Tuple[bool, str]:
    """
    Controls foreground window state: 'minimize', 'maximize', 'restore'.
    Uses Windows User32 APIs via ctypes.
    """
    if not sys.platform.startswith("win"):
        return False, "Window control is only supported on Windows."

    try:
        import ctypes
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False, "No active window found to control."

        SW_MAXIMIZE = 3
        SW_MINIMIZE = 6
        SW_RESTORE = 9

        cmd_map = {
            "maximize": (SW_MAXIMIZE, "Window maximized."),
            "minimize": (SW_MINIMIZE, "Window minimized."),
            "restore": (SW_RESTORE, "Window restored."),
        }

        if action in cmd_map:
            code, msg = cmd_map[action]
            user32.ShowWindow(hwnd, code)
            return True, msg

        return False, f"Unknown window action: {action}"
    except Exception as e:
        return False, f"Window control error: {e}"


def is_application_running(raw_name: str) -> Tuple[bool, str]:
    """Check whether a supported application currently has an active process."""
    app_key = normalize_app_name(raw_name)
    display_name = app_key.replace("vscode", "VS Code").replace("chatgpt", "ChatGPT").replace("whatsapp", "WhatsApp").title()
    proc_targets = {t.lower() for t in APP_PROCESS_MAP.get(app_key, [f"{app_key}.exe"])}

    try:
        for proc in psutil.process_iter(["name"]):
            pname = (proc.info.get("name") or "").lower()
            if pname in proc_targets:
                return True, f"{display_name} is currently running."
    except Exception as e:
        return False, f"Could not check running status for {display_name}: {e}"
    return False, f"{display_name} is not currently running."


def switch_to_application(raw_name: str) -> Tuple[bool, str]:
    """Switch focus to a running application window by natural name."""
    from modules.app_automation import find_window_by_name, focus_window

    app_key = normalize_app_name(raw_name)
    display_name = app_key.replace("vscode", "VS Code").replace("chatgpt", "ChatGPT").replace("whatsapp", "WhatsApp").title()
    search_terms = [display_name, app_key] + APP_ALIASES.get(app_key, [])[:2]

    for term in search_terms:
        win = find_window_by_name(term)
        if win and focus_window(win["hwnd"]):
            return True, f"Switched to {display_name}."

    running, _ = is_application_running(app_key)
    if running:
        return False, f"{display_name} is running, but I could not bring its window to the foreground."
    return False, f"{display_name} is not currently open."


def open_project_in_vscode(project_hint: str = "vision") -> Tuple[bool, str]:
    """Open the Vision project (or a matched workspace folder) in VS Code safely."""
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    target_dir = project_root
    hint = (project_hint or "").strip().lower()
    if hint and hint not in ("vision", "my vision", "current", "this", ""):
        docs_dir = os.path.expanduser("~/Documents")
        desktop_dir = os.path.expanduser("~/Desktop")
        for base in (project_root, docs_dir, desktop_dir):
            cand = os.path.join(base, project_hint.strip())
            if os.path.isdir(cand):
                target_dir = cand
                break

    vscode_exe = find_application_path("vscode") or shutil.which("code")
    if not vscode_exe:
        return False, "Sorry Sir, VS Code does not appear to be installed on this computer."

    try:
        subprocess.Popen([vscode_exe, target_dir], shell=False)
        return True, f"Opening {os.path.basename(target_dir)} in VS Code."
    except Exception as e:
        return False, f"Failed to open VS Code for {target_dir}: {e}"
