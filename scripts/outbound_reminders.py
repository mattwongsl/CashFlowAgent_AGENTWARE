"""Preview and submit an approved reminder to local Mailpit, not a real mailbox."""
import argparse
import json
import os

from dotenv import load_dotenv
from app.outbound_email import preview, send_to_mailpit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action_id", type=int)
    parser.add_argument("--send-reviewed", metavar="DIGEST", help="submit exactly the previewed message")
    args = parser.parse_args()
    load_dotenv()
    business = os.getenv("BUSINESS_EMAIL", "northboundbox@gmail.com")
    if args.send_reviewed:
        message_id = send_to_mailpit(args.action_id, business, args.send_reviewed)
        print(f"Captured by local Mailpit: {message_id}; this is not customer delivery.")
    else:
        print(json.dumps(preview(args.action_id, business), indent=2))


if __name__ == "__main__":
    main()
