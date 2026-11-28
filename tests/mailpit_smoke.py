"""Local Mailpit integration smoke test with a fake database."""
from datetime import date
import smtplib
from unittest.mock import patch
from scripts.simulate_incoming_email import build_message
from app.email_sources.mailpit_source import MailpitEmailSource

invoice = {"issued_date": "2026-01-01", "invoice_number": "NB-98765"}
customer = {"email": "customer@example.test"}
message = build_message(invoice, customer, "northboundbox@gmail.com", date(2026, 11, 25), "promise")
with smtplib.SMTP("127.0.0.1", 1025, timeout=5) as smtp:
    smtp.send_message(message)
seen = {}
def upsert(rows):
    added = 0
    for row in rows:
        if row["message_id"] not in seen:
            seen[row["message_id"]] = row
            added += 1
    return added
with patch("app.email_sources.mailpit_source.db.upsert_emails", side_effect=upsert):
    first = MailpitEmailSource().sync()
    second = MailpitEmailSource().sync()
assert first == 1 and second == 0
row = next(iter(seen.values()))
assert row["from_address"] == "customer@example.test" and "NB-98765" in row["body_text"]
print("Mailpit SMTP, API ingestion and repeated sync: OK")
