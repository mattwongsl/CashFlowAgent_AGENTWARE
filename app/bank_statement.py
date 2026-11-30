"""Parse a normalized bank statement before posting it through Supabase."""
import csv
from datetime import date
from decimal import Decimal, InvalidOperation
from io import StringIO

from app import db


def post_csv(statement: str, source: str, as_of: date, closing_balance: str) -> dict:
    source = source.strip()
    if not source or len(source) > 80:
        raise ValueError("Use a bank source name of 1 to 80 characters.")
    try:
        balance = Decimal(closing_balance)
    except InvalidOperation as exc:
        raise ValueError("Enter a valid closing balance in CAD.") from exc
    if not balance.is_finite() or abs(balance) >= 10**10 or balance != round(balance, 2):
        raise ValueError("Enter a valid closing balance in CAD cents.")
    if len(statement) > 500_000:
        raise ValueError("Use a statement smaller than 500,000 characters.")
    reader = csv.DictReader(StringIO(statement.lstrip("\ufeff")), strict=True)
    fields = ("external_id", "booked_on", "amount", "description")
    rows = []
    try:
        if not set(fields).issubset(reader.fieldnames or []):
            raise ValueError("CSV requires external_id, booked_on, amount, description and optionally invoice_number.")
        for row in reader:
            if None in row or any(row.get(key) is None for key in fields):
                raise ValueError("Each statement row must match the CSV header.")
            rows.append({key: (row.get(key) or "").strip() for key in (*fields, "invoice_number")})
    except csv.Error as exc:
        raise ValueError("The CSV is malformed.") from exc
    return db.import_bank_statement(source, as_of, str(balance), rows)
