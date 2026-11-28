"""Gmail inbox source — STUB (Option 2, later). Nothing here talks to Google yet.

PLAN
====
Libraries (add to requirements.txt when implementing, not yet):
    google-api-python-client, google-auth-oauthlib, google-auth-httplib2

Account: the dedicated demo inbox northboundbox@gmail.com (BUSINESS_EMAIL in .env). Staff and
internal mail use Gmail plus-aliases of it (northboundbox+linda@gmail.com, +daniel, +marta, +raj,
+shipping), so everything lands in this one inbox.

Auth (one-time, per developer):
  1. Google Cloud console → create a project → enable the Gmail API.
  2. OAuth consent screen → External → add northboundbox@gmail.com as a test user.
  3. Credentials → Create OAuth client ID → Desktop app → download as ./credentials.json
     (git-ignored).
  4. First run opens a browser for consent; the token is cached in ./token.json (git-ignored).
  Scopes: `https://www.googleapis.com/auth/gmail.readonly` now; later add `gmail.compose`
  (create reply drafts for owner approval) and `gmail.send` (send approved reminders).

sync():
  * cursor = db.get_sync_cursor("gmail")  (last Gmail historyId, stored in table sync_state)
  * First run (no cursor): users.messages.list(userId="me", q="newer_than:60d"), paging with
    pageToken; remember the max historyId seen.
  * Later runs: users.history.list(userId="me", startHistoryId=cursor,
    historyTypes=["messageAdded"]) → new message ids. If Google answers 404 (history too old),
    fall back to the full newer_than:60d listing.
  * For each id: users.messages.get(userId="me", id=..., format="full"):
      - body: walk payload.parts recursively; prefer mimeType text/plain, base64url-decode
        (`base64.urlsafe_b64decode(data + "==")`); fallback: text/html with tags stripped.
      - headers → From (split into from_name / from_address with email.utils.parseaddr), To, Cc,
        Subject, Date (email.utils.parsedate_to_datetime → received_at), Message-ID, In-Reply-To.
      - thread_id = Gmail threadId; labels = labelIds; attachment_names = filenames of parts
        with a non-empty filename; has_attachment = bool(attachment_names).
      - message_id = the Gmail message id; source = "gmail"; visible = True; held_back = False;
        all gt_* = None (real mail has no ground truth).
  * db.upsert_emails(rows) (idempotent on message_id), then db.set_sync_cursor("gmail", new_history_id).
  * Return the number of newly inserted emails.
"""
from __future__ import annotations

from app.email_sources.base import EmailSource


class GmailEmailSource(EmailSource):
    """Reads the real demo Gmail inbox (not implemented yet — see module docstring)."""

    name = "gmail"

    def __init__(self, credentials_path: str = "credentials.json", token_path: str = "token.json"):
        self.credentials_path = credentials_path
        self.token_path = token_path

    def _service(self):  # pragma: no cover - stub
        """Build an authorised Gmail API client (OAuth desktop flow, token cached in token.json)."""
        raise NotImplementedError("Gmail source not implemented yet — set EMAIL_SOURCE=seed.")

    def sync(self) -> int:  # pragma: no cover - stub
        raise NotImplementedError("Gmail source not implemented yet — set EMAIL_SOURCE=seed.")
