"""Watch seeded inbox records received since an explicit Toronto business date."""
import argparse
import time
from datetime import date, datetime
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from app import db
from app.email_forecast_worker import process_one
from app.plan_email_executor import process_approved
from app.email_pipeline.extractor import DeepSeekExtractor
from app.email_pipeline.service import process_batch


def poll_once(extractor, since, limit, *, today=None):
    """Run independent stages so a forecast error cannot block approved emails."""
    today = today or datetime.now(ZoneInfo('America/Toronto')).date()
    try:
        new_ids = db.get_new_seed_email_ids()
        ids = []
        for email in db.get_unprocessed_emails():
            if email.get('source') != 'seed' or email['message_id'] not in new_ids:
                continue
            received = datetime.fromisoformat(email['received_at'].replace('Z', '+00:00'))
            if received.tzinfo is not None and since <= received.astimezone(ZoneInfo('America/Toronto')).date() <= today:
                ids.append(email['message_id'])
        extraction = process_batch(extractor, today, limit=limit, source='seed', only_ids=ids, newest_first=True)
        if extraction:
            print({'eligible': len(ids), 'extraction': extraction}, flush=True)
    except Exception as exc:
        print(f'Seed inbox poll failed while extracting emails ({type(exc).__name__}); retrying later.', flush=True)
    try:
        forecast = process_one()
        if forecast != 'idle':
            print({'forecast': forecast}, flush=True)
    except Exception as exc:
        print(f'Seed inbox poll failed while running forecast ({type(exc).__name__}); check forecast activity for retries.', flush=True)
    try:
        actions = process_approved()
        if actions['sent'] or actions['blocked']:
            print({'plan_emails': actions}, flush=True)
    except Exception as exc:
        print(f'Seed inbox poll failed while executing approved plan emails ({type(exc).__name__}); retrying later.', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--since', type=date.fromisoformat, required=True,
                        help='Earliest Toronto receipt date to process; prevents accidental historical backlog processing')
    parser.add_argument('--interval', type=int, default=30)
    parser.add_argument('--limit', type=int, default=5)
    args = parser.parse_args()
    if args.interval < 5 or args.limit < 1:
        parser.error('interval must be at least 5 and limit must be positive')
    load_dotenv()
    extractor = DeepSeekExtractor()
    print(f'Watching seed emails received since {args.since}; polling every {args.interval}s.', flush=True)
    while True:
        poll_once(extractor, args.since, args.limit)
        time.sleep(args.interval)


if __name__ == '__main__':
    main()
