"""Continuously process validated-email forecast requests from the database."""
import argparse
import time
from dotenv import load_dotenv
from app.email_forecast_worker import process_one
from app.plan_email_executor import process_approved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--interval', type=int, default=30)
    args = parser.parse_args()
    if args.interval < 5:
        parser.error('interval must be at least 5 seconds')
    load_dotenv()
    while True:
        try:
            outcome = process_approved()
            if outcome['sent'] or outcome['blocked']:
                print(f"Plan email actions: {outcome['sent']} sent, {outcome['blocked']} blocked or unconfirmed.", flush=True)
            if process_one() == 'completed':
                continue
        except Exception:
            print('Email forecast could not complete; retrying later.', flush=True)
        time.sleep(args.interval)


if __name__ == '__main__':
    main()
