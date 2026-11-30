"""Incrementally import the dedicated business inbox through Gmail's read-only API."""
import base64
import os
from datetime import datetime, timezone
from email.utils import getaddresses, parseaddr
from html.parser import HTMLParser

from google.auth.transport.requests import AuthorizedSession

from app import db, gmail_sender
from app.email_sources.base import EmailSource


BASE_URL = "https://gmail.googleapis.com/gmail/v1/users/me"


class _PlainText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.fragments = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden += 1
        if tag in ("br", "p", "div", "tr") and not self.hidden:
            self.fragments.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.hidden:
            self.hidden -= 1

    def handle_data(self, data):
        if not self.hidden:
            self.fragments.append(data)


def _parts(payload):
    yield payload
    for part in payload.get("parts", []):
        yield from _parts(part)


def normalize(message, business):
    """Keep only inbound mail addressed to the configured inbox or one of its plus aliases."""
    labels = message.get("labelIds") or []
    if set(labels) & {"SENT", "DRAFT", "TRASH", "SPAM"}:
        return None
    payload = message.get("payload") or {}
    headers = {item["name"].lower(): item["value"] for item in payload.get("headers", [])}
    sender_name, sender = parseaddr(headers.get("from", ""))
    recipients = [headers[field] for field in ("to", "cc", "delivered-to") if headers.get(field)]
    local, _, domain = business.casefold().partition("@")

    def belongs(address):
        name, _, host = address.casefold().partition("@")
        return host == domain and (name == local or name.startswith(local + "+"))

    if not sender or belongs(sender) or not any(belongs(addr) for _, addr in getaddresses(recipients)):
        return None
    bodies = {"text/plain": [], "text/html": []}
    attachments = []
    for part in _parts(payload):
        if part.get("filename"):
            attachments.append(part["filename"])
            continue
        encoding = (part.get("body") or {}).get("data")
        mime_type = part.get("mimeType")
        if encoding and mime_type in bodies:
            decoded = base64.urlsafe_b64decode(encoding + "=" * (-len(encoding) % 4))
            bodies[mime_type].append(decoded.decode("utf-8", errors="replace"))
    text = "\n".join(bodies["text/plain"])
    if not text and bodies["text/html"]:
        parser = _PlainText()
        parser.feed("\n".join(bodies["text/html"]))
        text = "".join(parser.fragments)
    return {"message_id": "gmail:" + message["id"], "thread_id": message.get("threadId"), "source": "gmail",
            "from_name": sender_name or None, "from_address": sender.casefold(),
            "to_address": headers.get("to") or headers.get("delivered-to") or business,
            "cc": headers.get("cc"), "subject": headers.get("subject"), "body_text": text,
            "received_at": datetime.fromtimestamp(int(message["internalDate"]) / 1000, timezone.utc),
            "in_reply_to": headers.get("in-reply-to"), "labels": labels,
            "has_attachment": bool(attachments), "attachment_names": attachments}


def _get(session, path, params=None, *, missing_ok=False):
    response = session.get(f"{BASE_URL}/{path}", params=params, timeout=20)
    if missing_ok and response.status_code == 404:
        return None
    response.raise_for_status()
    return response.json()


def _pages(session, path, params, *, missing_ok=False):
    while True:
        page = _get(session, path, params, missing_ok=missing_ok)
        yield page
        token = page and page.get("nextPageToken")
        if not token:
            return
        params = {**params, "pageToken": token}


class GmailEmailSource(EmailSource):
    name = "gmail"

    def sync(self):
        business = os.getenv("BUSINESS_EMAIL", "").strip().casefold()
        if not business or "@" not in business:
            raise ValueError("Set BUSINESS_EMAIL to the dedicated Gmail inbox")
        lookback = int(os.getenv("GMAIL_IMPORT_DAYS", "7"))
        if not 1 <= lookback <= 60:
            raise ValueError("GMAIL_IMPORT_DAYS must be between 1 and 60")
        cursor_key = f"gmail:{business}"
        cursor = db.get_sync_cursor(cursor_key)
        creds = gmail_sender.credentials([gmail_sender.INBOX_SCOPE])
        with AuthorizedSession(creds) as session:
            profile = _get(session, "profile")
            if profile.get("emailAddress", "").casefold() != business:
                raise ValueError("Connected Gmail inbox does not match BUSINESS_EMAIL")
            # Capture the history cursor before a full read so new mail during paging is replayed.
            next_cursor = profile["historyId"]
            ids = set()
            if cursor:
                for page in _pages(session, "history", {"startHistoryId": cursor, "historyTypes": "messageAdded",
                                                        "labelId": "INBOX"}, missing_ok=True):
                    if page is None:
                        cursor = None  # Gmail expired the saved cursor.
                        break
                    next_cursor = page.get("historyId", next_cursor)
                    ids.update(item["message"]["id"] for event in page.get("history", [])
                               for item in event.get("messagesAdded", []))
            if not cursor:
                for page in _pages(session, "messages", {"labelIds": "INBOX", "q": f"newer_than:{lookback}d"}):
                    ids.update(item["id"] for item in page.get("messages", []))
            rows = []
            for message_id in sorted(ids):
                message = _get(session, f"messages/{message_id}", {"format": "full"}, missing_ok=True)
                row = normalize(message, business) if message else None
                if row:
                    rows.append(row)
            inserted = db.upsert_emails(rows)
            db.set_sync_cursor(cursor_key, str(next_cursor))
            return inserted
