"""Process a small inbox batch with DeepSeek; this writes processing outcomes."""
import argparse
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.email_pipeline.extractor import DeepSeekExtractor
from app.email_pipeline.service import process_batch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=5, help="maximum emails to claim (default 5)")
    parser.add_argument("--as-of", type=date.fromisoformat, default=datetime.now(ZoneInfo("America/Toronto")).date())
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit must be positive")
    print(process_batch(DeepSeekExtractor(), args.as_of, args.limit))


if __name__ == "__main__":
    main()
