"""OAuth for Google APIs, one token per company and service.

Tokens are stored in the operating system's secure store (Windows Credential Manager,
macOS Keychain) via `keyring`, under service "aiblogger" and name "<slug>:<service>".
They are never written to project files. To revoke: `aiblogger disconnect <slug> gsc`,
or remove "AI Blogger"/your OAuth app at https://myaccount.google.com/permissions.
"""

from __future__ import annotations

import json
from pathlib import Path

KEYRING_SERVICE = "aiblogger"


def _key(slug: str, service: str) -> str:
    return f"{slug}:{service}"


def connect(slug: str, service: str, client_secret: Path, scopes: list[str]) -> None:
    """Open the browser for the user to grant access, then store the token."""
    import keyring
    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_secrets_file(str(client_secret), scopes)
    creds = flow.run_local_server(port=0, prompt="consent")
    keyring.set_password(KEYRING_SERVICE, _key(slug, service), creds.to_json())


def load_credentials(slug: str, service: str, scopes: list[str]):
    import keyring
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    raw = keyring.get_password(KEYRING_SERVICE, _key(slug, service))
    if not raw:
        raise PermissionError(f"Not connected. Run: aiblogger connect {slug} {service} --client-secret <file>")
    creds = Credentials.from_authorized_user_info(json.loads(raw), scopes)
    if not creds.valid and creds.refresh_token:
        creds.refresh(Request())
        keyring.set_password(KEYRING_SERVICE, _key(slug, service), creds.to_json())
    return creds


def disconnect(slug: str, service: str) -> bool:
    """Revoke the token at Google and delete it locally. Returns True if one existed."""
    import httpx
    import keyring

    raw = keyring.get_password(KEYRING_SERVICE, _key(slug, service))
    if not raw:
        return False
    token = json.loads(raw).get("refresh_token") or json.loads(raw).get("token")
    if token:
        try:
            httpx.post("https://oauth2.googleapis.com/revoke", params={"token": token}, timeout=20)
        except httpx.HTTPError:
            pass  # still delete locally; user can revoke in their Google account
    keyring.delete_password(KEYRING_SERVICE, _key(slug, service))
    return True
