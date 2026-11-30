"""Queue one forecast of the current snapshot, including previously injected data."""
from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo
from dotenv import load_dotenv
from app import db


def main():
    load_dotenv()
    db.queue_manual_forecast('manual:' + str(uuid4()), datetime.now(ZoneInfo('America/Toronto')).date())
    print('One forecast queued. A running forecast worker will process it.')


if __name__ == '__main__':
    main()
