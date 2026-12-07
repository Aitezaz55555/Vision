"""
VISION AI - Official Gmail OAuth2 Integration
Uses Google OAuth2 (google-auth-oauthlib + google-api-python-client) with
minimum required scopes and Windows Credential Manager token storage.

Distinguishes:
- not_configured (no OAuth client JSON in data/oauth/gmail_credentials.json)
- auth_required / auth_failed
- network_error
- genuinely empty inbox (unread_count == 0)
Never sends emails without explicit user confirmation.
"""

import base64
from email.mime.text import MIMEText
import json
from typing import Any, Dict, List, Optional

from modules.credentials import get_oauth_client_path, get_secret, load_oauth_client_config, store_secret

GMAIL_SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
]
GMAIL_TOKEN_KEY = "gmail_oauth_token_json"


class GmailClient:
    """Secure, least-privilege Gmail API wrapper."""

    def __init__(self, creds_loader=None, service_builder=None):
        self._creds_loader = creds_loader
        self._service_builder = service_builder

    def _load_credentials(self, interactive: bool = False):
        if self._creds_loader is not None:
            return self._creds_loader(interactive=interactive)

        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow

        client_cfg = load_oauth_client_config("gmail")
        token_raw = get_secret(GMAIL_TOKEN_KEY)
        creds = None

        if token_raw:
            try:
                creds = Credentials.from_authorized_user_info(json.loads(token_raw), GMAIL_SCOPES)
            except Exception:
                creds = None

        if creds and creds.valid:
            return creds, "ok", ""

        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                store_secret(GMAIL_TOKEN_KEY, creds.to_json())
                return creds, "ok", ""
            except Exception as e:
                if not interactive:
                    return None, "auth_failed", f"Gmail token refresh failed: {e}"

        if not client_cfg:
            path = get_oauth_client_path("gmail")
            return None, "not_configured", f"Gmail OAuth client file not found at {path}."

        if not interactive:
            return None, "auth_required", "Gmail authentication is required. Say 'connect Gmail' to sign in via OAuth."

        try:
            flow = InstalledAppFlow.from_client_config(client_cfg, GMAIL_SCOPES)
            creds = flow.run_local_server(port=0)
            store_secret(GMAIL_TOKEN_KEY, creds.to_json())
            return creds, "ok", ""
        except Exception as e:
            return None, "auth_failed", f"Gmail OAuth sign-in failed: {e}"

    def _get_service(self, interactive: bool = False):
        creds, status, err = self._load_credentials(interactive=interactive)
        if not creds:
            return None, status, err
        if self._service_builder is not None:
            return self._service_builder(creds), "ok", ""
        try:
            from googleapiclient.discovery import build
            service = build("gmail", "v1", credentials=creds, cache_discovery=False)
            return service, "ok", ""
        except Exception as e:
            return None, "error", f"Failed to initialize Gmail client: {e}"

    def authenticate(self) -> Dict[str, Any]:
        _, status, err = self._load_credentials(interactive=True)
        if status == "ok":
            return {"ok": True, "status": "ok", "message": "Gmail connected securely via OAuth2, Sir."}
        return {"ok": False, "status": status, "message": err}

    def get_unread_count(self) -> Dict[str, Any]:
        service, status, err = self._get_service(interactive=False)
        if not service:
            return {"ok": False, "status": status, "unread_count": None, "message": err}
        try:
            res = service.users().messages().list(userId="me", q="is:unread in:inbox", maxResults=100).execute()
            est = int(res.get("resultSizeEstimate", len(res.get("messages", []))))
            return {
                "ok": True,
                "status": "ok",
                "unread_count": est,
                "message": f"You have {est} unread email{'s' if est != 1 else ''} in Gmail, Sir.",
            }
        except Exception as e:
            low = str(e).lower()
            st = "network_error" if any(k in low for k in ("timed out", "connection", "getaddrinfo", "socket")) else "api_error"
            return {"ok": False, "status": st, "unread_count": None, "message": f"Gmail check failed: {e}"}

    def list_recent_emails(self, query: str = "", limit: int = 5) -> Dict[str, Any]:
        service, status, err = self._get_service(interactive=False)
        if not service:
            return {"ok": False, "status": status, "emails": [], "message": err}
        try:
            res = service.users().messages().list(userId="me", q=query or "in:inbox", maxResults=max(1, min(limit, 10))).execute()
            msgs = res.get("messages", [])
            if not msgs:
                return {"ok": True, "status": "empty", "emails": [], "message": "No matching emails found in Gmail."}
            items: List[Dict[str, str]] = []
            for m in msgs:
                detail = service.users().messages().get(
                    userId="me", id=m["id"], format="metadata", metadataHeaders=["From", "Subject", "Date"]
                ).execute()
                headers = {h["name"].lower(): h["value"] for h in detail.get("payload", {}).get("headers", [])}
                items.append({
                    "id": m["id"],
                    "from": headers.get("from", "Unknown"),
                    "subject": headers.get("subject", "(No subject)"),
                    "date": headers.get("date", ""),
                    "snippet": detail.get("snippet", ""),
                })
            return {"ok": True, "status": "ok", "emails": items, "message": f"Retrieved {len(items)} email(s) from Gmail."}
        except Exception as e:
            low = str(e).lower()
            st = "network_error" if any(k in low for k in ("timed out", "connection", "getaddrinfo", "socket")) else "api_error"
            return {"ok": False, "status": st, "emails": [], "message": f"Gmail search failed: {e}"}

    def create_draft(self, to: str, subject: str, body: str) -> Dict[str, Any]:
        service, status, err = self._get_service(interactive=False)
        if not service:
            return {"ok": False, "status": status, "message": err}
        try:
            mime_msg = MIMEText(body or "")
            mime_msg["to"] = to
            mime_msg["subject"] = subject
            raw = base64.urlsafe_b64encode(mime_msg.as_bytes()).decode("ascii")
            draft = service.users().drafts().create(userId="me", body={"message": {"raw": raw}}).execute()
            return {"ok": True, "status": "ok", "draft_id": draft.get("id", ""), "message": f"Created Gmail draft to {to}."}
        except Exception as e:
            return {"ok": False, "status": "api_error", "message": f"Failed to create Gmail draft: {e}"}

    def prepare_send_email(self, to: str, subject: str, body: str) -> Dict[str, Any]:
        """Require explicit user confirmation before sending any email."""
        return {
            "action": "gmail_send",
            "to": to.strip(),
            "subject": subject.strip(),
            "body": body.strip(),
            "needs_confirmation": True,
            "prompt": f"Sir, please confirm: send Gmail to {to} with subject '{subject}'? Say YES to confirm or NO to cancel.",
        }

    def execute_send_email(self, to: str, subject: str, body: str) -> Dict[str, Any]:
        service, status, err = self._get_service(interactive=False)
        if not service:
            return {"ok": False, "status": status, "message": err}
        try:
            mime_msg = MIMEText(body or "")
            mime_msg["to"] = to
            mime_msg["subject"] = subject
            raw = base64.urlsafe_b64encode(mime_msg.as_bytes()).decode("ascii")
            sent = service.users().messages().send(userId="me", body={"raw": raw}).execute()
            return {"ok": True, "status": "ok", "message_id": sent.get("id", ""), "message": f"Gmail sent to {to}, Sir."}
        except Exception as e:
            return {"ok": False, "status": "api_error", "message": f"Failed to send Gmail: {e}"}


_default_gmail: Optional[GmailClient] = None


def get_gmail_client() -> GmailClient:
    global _default_gmail
    if _default_gmail is None:
        _default_gmail = GmailClient()
    return _default_gmail
