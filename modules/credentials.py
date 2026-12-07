"""
VISION AI - Secure Credential & OAuth Token Vault
Uses Windows Credential Manager (`keyring`) as primary storage, with a Windows
DPAPI-encrypted local vault fallback (`CryptProtectData` / `CryptUnprotectData`)
when Credential Manager is restricted. Secrets are NEVER stored in plaintext
and NEVER exposed to the LLM or logs.
"""

import base64
import ctypes
from ctypes import wintypes
import json
import os
import sys
from typing import Optional

SERVICE_NAME = "VISION_AI_ASSISTANT"
SCRIPT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OAUTH_DIR = os.path.join(SCRIPT_DIR, "data", "oauth")
DPAPI_VAULT_PATH = os.path.join(OAUTH_DIR, ".vault.dpapi.json")


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi_protect(plaintext: str) -> Optional[str]:
    if not sys.platform.startswith("win"):
        return None
    raw = plaintext.encode("utf-8")
    in_buf = ctypes.create_string_buffer(raw, len(raw))
    in_blob = _DATA_BLOB(len(raw), in_buf)
    out_blob = _DATA_BLOB()
    if not ctypes.windll.crypt32.CryptProtectData(ctypes.byref(in_blob), "VISION", None, None, None, 0, ctypes.byref(out_blob)):
        return None
    try:
        enc = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        return base64.b64encode(enc).decode("ascii")
    finally:
        ctypes.windll.kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(b64_cipher: str) -> Optional[str]:
    if not sys.platform.startswith("win"):
        return None
    raw = base64.b64decode(b64_cipher.encode("ascii"))
    in_buf = ctypes.create_string_buffer(raw, len(raw))
    in_blob = _DATA_BLOB(len(raw), in_buf)
    out_blob = _DATA_BLOB()
    if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)):
        return None
    try:
        dec = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        return dec.decode("utf-8")
    finally:
        ctypes.windll.kernel32.LocalFree(out_blob.pbData)


def _load_dpapi_map() -> dict:
    if not os.path.isfile(DPAPI_VAULT_PATH):
        return {}
    try:
        with open(DPAPI_VAULT_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_dpapi_map(data: dict):
    os.makedirs(OAUTH_DIR, exist_ok=True)
    tmp = DPAPI_VAULT_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, DPAPI_VAULT_PATH)


def store_secret(key: str, value: str) -> bool:
    """Store a secret in Windows Credential Manager, falling back to DPAPI-encrypted storage."""
    if not key or value is None:
        return False
    try:
        import keyring
        keyring.set_password(SERVICE_NAME, key, str(value))
        return True
    except Exception:
        pass

    enc = _dpapi_protect(str(value))
    if enc is None:
        return False
    data = _load_dpapi_map()
    data[key] = enc
    _save_dpapi_map(data)
    return True


def get_secret(key: str) -> Optional[str]:
    """Retrieve a secret from Windows Credential Manager or DPAPI-encrypted fallback."""
    if not key:
        return None
    try:
        import keyring
        val = keyring.get_password(SERVICE_NAME, key)
        if val is not None:
            return val
    except Exception:
        pass

    data = _load_dpapi_map()
    enc = data.get(key)
    if enc:
        return _dpapi_unprotect(enc)
    return None


def delete_secret(key: str) -> bool:
    """Delete a secret from both Windows Credential Manager and DPAPI fallback."""
    if not key:
        return False
    deleted = False
    try:
        import keyring
        keyring.delete_password(SERVICE_NAME, key)
        deleted = True
    except Exception:
        pass

    data = _load_dpapi_map()
    if key in data:
        del data[key]
        _save_dpapi_map(data)
        deleted = True
    return deleted


def get_oauth_client_path(provider: str) -> str:
    """Return expected path for OAuth client configuration (e.g., gmail_credentials.json)."""
    os.makedirs(OAUTH_DIR, exist_ok=True)
    return os.path.join(OAUTH_DIR, f"{provider.lower().strip()}_credentials.json")


def load_oauth_client_config(provider: str) -> Optional[dict]:
    """Load non-secret OAuth client config (client_id, tenant_id, etc.) if configured."""
    path = get_oauth_client_path(provider)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception:
        return None
