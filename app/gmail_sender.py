"""Gmail OAuth and sending for the local single-user dashboard."""
import base64
import os
from pathlib import Path

import requests
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials

SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/userinfo.email",
]
INBOX_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"


def token_path():
    return Path(os.environ.get("GMAIL_TOKEN_PATH", "token.json"))


def credentials(required_scopes=SCOPES):
    path = token_path()
    if not path.is_file():
        raise RuntimeError("Gmail is not connected; run the Gmail authorization command")
    creds = Credentials.from_authorized_user_file(str(path))
    if not creds.has_scopes(required_scopes):
        raise RuntimeError("Gmail authorization is missing required scopes; reconnect with --inbox for inbox access")
    if not creds.valid:
        if not creds.refresh_token:
            raise RuntimeError("Gmail authorization expired; reconnect")
        creds.refresh(Request())
    return creds


def authorized_sender(expected_address):
    """Check the OAuth account before claiming an action or sending."""
    creds = credentials()
    response = requests.get("https://www.googleapis.com/oauth2/v2/userinfo",
                            headers={"Authorization": f"Bearer {creds.token}"}, timeout=15)
    response.raise_for_status()
    info = response.json()
    if not info.get("verified_email") or info.get("email", "").casefold() != expected_address.casefold():
        raise ValueError("Connected Gmail account does not match BUSINESS_EMAIL")
    return creds


def send(creds, message):
    """Submit once. Callers must treat any error as an uncertain outcome."""
    raw = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")
    response = requests.post("https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
                             headers={"Authorization": f"Bearer {creds.token}"},
                             json={"raw": raw}, timeout=30)
    response.raise_for_status()
    result = response.json()
    if not isinstance(result.get("id"), str) or not result["id"]:
        raise RuntimeError("Gmail response did not contain a message ID")
    return result["id"]
