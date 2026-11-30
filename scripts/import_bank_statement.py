"""Import a reconciled CAD bank statement and queue a cash forecast."""
import argparse
import json
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

from app.bank_statement import post_csv


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_file")
    parser.add_argument("--source", required=True, help="stable nonsecret source name for this bank account")
    parser.add_argument("--as-of", required=True, type=date.fromisoformat, help="statement closing date")
    parser.add_argument("--closing-balance", required=True)
    args = parser.parse_args()
    load_dotenv()
    try:
        print(json.dumps(post_csv(Path(args.csv_file).read_text(encoding="utf-8-sig"),
                                  args.source, args.as_of, args.closing_balance)))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
