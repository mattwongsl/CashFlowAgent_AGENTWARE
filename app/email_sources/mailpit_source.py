"""Import inbound local Mailpit messages into the existing inbox, idempotently."""
import os
from urllib.parse import quote
import httpx
from app import db
from app.email_sources.base import EmailSource


def normalize(message, summary, business):
    """Convert a Mailpit message; ignore outbound and unrelated recipients."""
    sender = (message.get("From") or {}).get("Address", "").lower()
    recipients = [x.get("Address", "").lower() for x in (message.get("To") or [])]
    business = business.lower()
    local, _, domain = business.partition("@")
    def is_business(address):
        a, _, d = address.partition("@")
        return d == domain and (a == local or a.startswith(local + "+"))
    if not sender or is_business(sender) or not any(is_business(x) for x in recipients):
        return None
    attachments = message.get("Attachments") or []
    return {"message_id": "mailpit:" + summary["ID"], "source": "mailpit",
            "from_name": (message.get("From") or {}).get("Name"), "from_address": sender,
            "to_address": ", ".join(recipients), "subject": message.get("Subject"),
            "body_text": message.get("Text") or "", "received_at": summary["Created"],
            "has_attachment": bool(attachments),
            "attachment_names": [a.get("FileName") for a in attachments if a.get("FileName")],
            "labels": message.get("Tags") or []}


class MailpitEmailSource(EmailSource):
    name = "mailpit"

    def sync(self):
        """Fetch pages and insert inbound messages; repeating sync skips duplicates."""
        business = os.getenv("BUSINESS_EMAIL", "northboundbox@gmail.com")
        inserted, start, page_size = 0, 0, 100
        with httpx.Client(base_url="http://127.0.0.1:8025", timeout=10) as client:
            while True:
                response = client.get("/api/v1/messages", params={"start": start, "limit": page_size})
                response.raise_for_status()
                messages = response.json().get("messages") or []
                for summary in messages:
                    detail = client.get("/api/v1/message/" + quote(summary["ID"], safe=""))
                    detail.raise_for_status()
                    row = normalize(detail.json(), summary, business)
                    if row:
                        inserted += db.upsert_emails([row])
                if len(messages) < page_size:
                    break
                start += len(messages)
        return inserted
