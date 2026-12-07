"""
VISION AI - Single Instance Lock
Ensures only one instance of VISION AI runs at a time on Windows.
Uses a Windows named mutex with use_last_error=True (ctypes.get_last_error())
so ERROR_ALREADY_EXISTS (183) is reliably detected across separate processes.
"""

import sys
import os

_mutex_handle = None


def acquire_instance_lock(mutex_name: str = "VisionAI_Assistant_SingleInstance_Mutex") -> bool:
    """
    Acquires a named Windows mutex to guarantee single-instance execution.
    Returns True if this is the only instance, False if another instance is already active.
    """
    global _mutex_handle

    if not sys.platform.startswith("win"):
        lock_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "vision.lock")
        os.makedirs(os.path.dirname(lock_file), exist_ok=True)
        try:
            import fcntl
            f = open(lock_file, "w")
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            _mutex_handle = f
            return True
        except Exception:
            return False

    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        ERROR_ALREADY_EXISTS = 183

        ctypes.set_last_error(0)
        handle = kernel32.CreateMutexW(None, False, mutex_name)
        last_error = ctypes.get_last_error()

        if last_error == ERROR_ALREADY_EXISTS:
            if handle:
                kernel32.CloseHandle(handle)
            return False

        if not handle:
            return False

        _mutex_handle = handle
        return True
    except Exception as e:
        print(f"[InstanceLock] Critical: failed to initialize single-instance mutex: {e}")
        return False


def release_instance_lock():
    """Releases the instance mutex if held."""
    global _mutex_handle
    if _mutex_handle and sys.platform.startswith("win"):
        try:
            import ctypes
            ctypes.windll.kernel32.CloseHandle(_mutex_handle)
        except Exception:
            pass
        _mutex_handle = None
