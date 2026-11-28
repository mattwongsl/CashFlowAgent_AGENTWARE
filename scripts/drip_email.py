"""Release the next held-back story email (live-demo trigger) and print it.

    python scripts/drip_email.py

Order (oldest first): the FreshMart payment-cycle email (the demo trigger), then the Ontario Craft
Distributors remittance (the "next day, did the money arrive?" step).
`python -m db.reset --agent-only --yes` hides them again.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.email_sources import get_email_source  # noqa: E402
from app.email_sources.seeded_source import SeededEmailSource  # noqa: E402


def main() -> None:
    source = get_email_source()
    if not isinstance(source, SeededEmailSource):
        sys.exit("drip_email only works with EMAIL_SOURCE=seed.")
    email = source.release_next()
    if email is None:
        print("No held-back emails left. Reset with: python -m db.reset --agent-only --yes")
        return
    print(f"Released {email['message_id']}  ({email['received_at']})")
    print(f"From:    {email['from_name']} <{email['from_address']}>")
    print(f"To:      {email['to_address']}" + (f"   Cc: {email['cc']}" if email.get("cc") else ""))
    print(f"Subject: {email['subject']}")
    if email.get("attachment_names"):
        print(f"Attach:  {', '.join(email['attachment_names'])}")
    print("-" * 78)
    print(email["body_text"])


if __name__ == "__main__":
    main()
