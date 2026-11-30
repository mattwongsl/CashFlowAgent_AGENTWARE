"""Poll local Mailpit and automatically process newly imported inbound mail.

Only Mailpit-sourced records are processed; the seeded backlog is untouched.
Keep this worker and Mailpit running while automatic monitoring is desired.
"""
import argparse
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from dotenv import load_dotenv
from app.email_sources.mailpit_source import MailpitEmailSource
from app.email_pipeline.extractor import DeepSeekExtractor
from app.email_pipeline.service import process_batch
from app.email_forecast_worker import process_one


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interval", type=int, default=30, help="poll interval in seconds (minimum 5)")
    parser.add_argument("--limit", type=int, default=5, help="maximum messages per poll")
    args = parser.parse_args()
    if args.interval < 5 or args.limit < 1:
        parser.error("interval must be at least 5 seconds and limit must be positive")
    load_dotenv()
    source, extractor = MailpitEmailSource(), DeepSeekExtractor()
    print("Watching Mailpit; press Ctrl-C to stop.", flush=True)
    try:
        while True:
            try:
                imported = source.sync()
                today = datetime.now(ZoneInfo("America/Toronto")).date()
                result = process_batch(extractor, today, args.limit, source="mailpit")
                forecast = process_one()
                if imported or result:
                    print({"imported": imported, "forecast": forecast, **result}, flush=True)
            except Exception:
                print("Poll failed; retrying at next interval. Check Mailpit and database connectivity.", flush=True)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
