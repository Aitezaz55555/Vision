"""
VISION AI - Official Microsoft Outlook / Graph OAuth2 Integration
Uses MSAL (PublicClientApplication) + Microsoft Graph REST API v1.0 with
minimum required scopes and Windows Credential Manager token cache storage.

Distinguishes:
- not_configured (no client_id JSON in data/oauth/outlook_credentials.json)
- auth_required / auth_failed
- network_error
- genuinely empty inbox (unread_count == 0)
Never sends emails without explicit user confirmation.
"""

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

from modules.credentials import get_oauth_client_path, get_secret, load_oauth_client_config, store_secret

OUTLOOK_SCOPES = ["User.Read", "Mail.Read", "Mail.ReadWrite", "Mail.Send"]
OUTLOOK_CACHE_KEY = "outlook_msal_token_cache"
GRAPH_BASE = "https://graph.microsoft.com/v1.0"


class OutlookClient:
    """Secure, least-privilege Microsoft Graph Outlook wrapper."""

    def __init__(self, token_provider=None, graph_requester=None):
        self._token_provider = token_provider
        self._graph_requester = graph_requester

    def _acquire_token(self, interactive: bool = False):
        if self._token_provider is not None:
            return self._token_provider(interactive=interactive)

        import msal

        cfg = load_oauth_client_config("outlook")
        if not cfg or not cfg.get("client_id"):
            path = get_oauth_client_path("outlook")
            return None, "not_configured", f"Outlook OAuth client config not found at {path}."

        client_id = cfg["client_id"]
        authority = cfg.get("authority", "https://login.microsoftonline.com/common")

        cache = msal.SerializableTokenCache()
        raw_cache = get_secret(OUTLOOK_CACHE_KEY)
        if raw_cache:
            try:
                cache.deserialize(raw_cache)
            except Exception:
                pass

        app = msal.PublicClientApplication(client_id, authority=authority, token_cache=cache)
        accounts = app.get_accounts()
        result = None
        if accounts:
            result = app.acquire_token_silent(OUTLOOK_SCOPES, account=accounts[0])

        if not result and interactive:
            try:
                result = app.acquire_token_interactive(scopes=OUTLOOK_SCOPES)
            except Exception as e:
                return None, "auth_failed", f"Outlook OAuth sign-in failed: {e}"

        if cache.has_state_changed:
            store_secret(OUTLOOK_CACHE_KEY, cache.serialize())

        if result and "access_token" in result:
            return result["access_token"], "ok", ""

        if not interactive:
            return None, "auth_required", "Outlook authentication is required. Say 'connect Outlook' to sign in via OAuth."
        err_desc = (result or {}).get("error_description") or (result or {}).get("error") or "Unknown auth error"
        return None, "auth_failed", f"Outlook authentication failed: {err_desc}"

    def _graph_request(self, method: str, endpoint: str, token: str, payload: Optional[dict] = None, timeout: float = 8.0) -> Dict[str, Any]:
        if self._graph_requester is not None:
            return self._graph_requester(method, endpoint, token, payload)

        url = f"{GRAPH_BASE}{endpoint}"
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
        }
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode("utf-8")

        req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
            return json.loads(raw) if raw.strip() else {}

    def authenticate(self) -> Dict[str, Any]:
        token, status, err = self._acquire_token(interactive=True)
        if token and status == "ok":
            return {"ok": True, "status": "ok", "message": "Outlook connected securely via Microsoft OAuth2, Sir."}
        return {"ok": False, "status": status, "message": err}

    def get_unread_count(self) -> Dict[str, Any]:
        token, status, err = self._acquire_token(interactive=False)
        if not token:
            return {"ok": False, "status": status, "unread_count": None, "message": err}
        try:
            data = self._graph_request("GET", "/me/mailFolders/inbox?$select=unreadItemCount", token)
            cnt = int(data.get("unreadItemCount", 0))
            return {
                "ok": True,
                "status": "ok",
                "unread_count": cnt,
                "message": f"You have {cnt} unread email{'s' if cnt != 1 else ''} in Outlook, Sir.",
            }
        except Exception as e:
            low = str(e).lower()
            st = "network_error" if any(k in low for k in ("timed out", "connection", "getaddrinfo", "urlopen")) else "api_error"
            return {"ok": False, "status": st, "unread_count": None, "message": f"Outlook check failed: {e}"}

    def list_recent_emails(self, query: str = "", limit: int = 5) -> Dict[str, Any]:
        token, status, err = self._acquire_token(interactive=False)
        if not token:
            return {"ok": False, "status": status, "emails": [], "message": err}
        try:
            top = max(1, min(limit, 10))
            ep = f"/me/mailFolders/inbox/messages?$top={top}&$select=id,subject,from,receivedDateTime,bodyPreview"
            if query:
                ep += f"&$search={urllib.parse.quote(query)}"
            data = self._graph_request("GET", ep, token)
            vals = data.get("value", [])
            if not vals:
                return {"ok": True, "status": "empty", "emails": [], "message": "No matching emails found in Outlook."}
            items: List[Dict[str, str]] = []
            for m in vals:
                sender = ((m.get("from") or {}).get("emailAddress") or {}).get("address", "Unknown")
                items.append({
                    "id": m.get("id", ""),
                    "from": sender,
                    "subject": m.get("subject", "(No subject)"),
                    "date": m.get("receivedDateTime", ""),
                    "snippet": m.get("bodyPreview", ""),
                })
            return {"ok": True, "status": "ok", "emails": items, "message": f"Retrieved {len(items)} email(s) from Outlook."}
        except Exception as e:
            low = str(e).lower()
            st = "network_error" if any(k in low for k in ("timed out", "connection", "getaddrinfo", "urlopen")) else "api_error"
            return {"ok": False, "status": st, "emails": [], "message": f"Outlook search failed: {e}"}

    def create_draft(self, to: str, subject: str, body: str) -> Dict[str, Any]:
        token, status, err = self._acquire_token(interactive=False)
        if not token:
            return {"ok": False, "status": status, "message": err}
        try:
            payload = {
                "subject": subject,
                "body": {"contentType": "Text", "content": body},
                "toRecipients": [{"emailAddress": {"address": to}}],
            }
            res = self._graph_request("POST", "/me/messages", token, payload=payload)
            return {"ok": True, "status": "ok", "draft_id": res.get("id", ""), "message": f"Created Outlook draft to {to}."}
        except Exception as e:
            return {"ok": False, "status": "api_error", "message": f"Failed to create Outlook draft: {e}"}

    def prepare_send_email(self, to: str, subject: str, body: str) -> Dict[str, Any]:
        """Require explicit user confirmation before sending any email."""
        return {
            "action": "outlook_send",
            "to": to.strip(),
            "subject": subject.strip(),
            "body": body.strip(),
            "needs_confirmation": True,
            "prompt": f"Sir, please confirm: send Outlook email to {to} with subject '{subject}'? Say YES to confirm or NO to cancel.",
        }

    def execute_send_email(self, to: str, subject: str, body: str) -> Dict[str, Any]:
        token, status, err = self._acquire_token(interactive=False)
        if not token:
            return {"ok": False, "status": status, "message": err}
        try:
            payload = {
                "message": {
                    "subject": subject,
                    "body": {"contentType": "Text", "content": body},
                    "toRecipients": [{"emailAddress": {"address": to}}],
                },
                "saveToSentItems": True,
            }
            self._graph_request("POST", "/me/sendMail", token, payload=payload)
            return {"ok": True, "status": "ok", "message": f"Outlook email sent to {to}, Sir."}
        except Exception as e:
            return {"ok": False, "status": "api_error", "message": f"Failed to send Outlook email: {e}"}


_default_outlook: Optional[OutlookClient] = None


def get_outlook_client() -> OutlookClient:
    global _default_outlook
    if _default_outlook is None:
        _default_outlook = OutlookClient()
    return _default_outlook
