"""Continuously process validated-email forecast requests from the database."""
import argparse
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from dotenv import load_dotenv
from app import control, db
from app.email_forecast_worker import process_one
from app.plan_email_executor import process_approved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--interval', type=int, default=30)
    parser.add_argument('--inbox', choices=('gmail', 'mailpit'), help='sync and classify incoming email from this source')
    parser.add_argument('--outbox', choices=('gmail', 'mailpit'), help='defaults to Mailpit with a Mailpit inbox and Gmail otherwise')
    parser.add_argument('--daily', action='store_true', help='also request one forecast per business date')
    parser.add_argument('--no-send', action='store_true', help='process follow-ups and forecasts without sending Gmail')
    args = parser.parse_args()
    if args.interval < 5:
        parser.error('interval must be at least 5 seconds')
    load_dotenv()
    transport = args.outbox or ('mailpit' if args.inbox == 'mailpit' else 'gmail')
    source = extractor = None
    if args.inbox:
        from app.email_pipeline.extractor import DeepSeekExtractor
        from app.email_pipeline.service import process_batch
        from app.email_sources.gmail_source import GmailEmailSource
        from app.email_sources.mailpit_source import MailpitEmailSource
        source = GmailEmailSource() if args.inbox == 'gmail' else MailpitEmailSource()
        extractor = DeepSeekExtractor()
    next_inbox_poll = 0.0
    while True:
        if source and time.monotonic() >= next_inbox_poll:
            next_inbox_poll = time.monotonic() + args.interval
            try:
                control.check()
                today = datetime.now(ZoneInfo('America/Toronto')).date()
                imported = source.sync()
                if imported:
                    print(f"Imported {imported} inbound messages.", flush=True)
                process_batch(extractor, today, limit=10, source=source.name, newest_first=True)
            except control.Killed:
                pass
            except Exception as exc:
                print(f"Inbox poll failed ({type(exc).__name__}). Check inbox connection and authorization.", flush=True)
        try:
            control.check()
            db.queue_cash_monitoring(daily=args.daily)
            if not args.no_send:
                outcome = process_approved(transport=transport)
                if outcome['sent'] or outcome['blocked']:
                    verb = 'captured in Mailpit' if transport == 'mailpit' else 'submitted to Gmail'
                    print(f"Plan email actions: {outcome['sent']} {verb}, {outcome['blocked']} blocked or unconfirmed.", flush=True)
            if process_one(mailpit_workflow=args.inbox == 'mailpit' and transport == 'mailpit') == 'completed':
                continue
        except control.Killed:
            pass
        except Exception:
            print('Email forecast could not complete; retrying later.', flush=True)
        time.sleep(args.interval)


if __name__ == '__main__':
    main()
