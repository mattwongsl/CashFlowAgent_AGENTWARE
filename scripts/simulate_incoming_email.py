"""Send one template-based customer message to local Mailpit.

The current accounting snapshot must match the requested simulation date.
No hidden seed outcomes or ground-truth fields are read.
"""
import argparse
import smtplib
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_DOWN
from email.message import EmailMessage
from email.utils import format_datetime
from typing import Literal, get_args
from zoneinfo import ZoneInfo
import os
from dotenv import load_dotenv
from app import db


DemoEmailScenario = Literal['promise', 'delay', 'dispute', 'extension', 'remittance', 'partial_dispute']


def build_message(invoice, customer, business_email, as_of, scenario: DemoEmailScenario):
    """Render a synthetic scenario from an already-issued open invoice."""
    if date.fromisoformat(invoice["issued_date"]) > as_of:
        raise ValueError("Invoice was not issued by the simulated date")
    sender = customer.get("ap_email") or customer.get("email")
    if not sender:
        raise ValueError("Customer has no contact address")
    number = invoice["invoice_number"]
    target = (as_of + timedelta(days=7)).isoformat()
    if scenario == 'extension':
        due = date.fromisoformat(invoice.get('due_date') or as_of.isoformat())
        requested = max(due, as_of) + timedelta(days=14)
        body = f"Could you extend the payment deadline for invoice {number} to {requested}? Please confirm if that works."
    elif scenario == 'partial_dispute':
        outstanding = Decimal(str(invoice['amount_outstanding']))
        amount = (outstanding / 2).quantize(Decimal('0.01'), rounding=ROUND_DOWN)
        if amount <= 0:
            raise ValueError('Choose an invoice with at least CAD $0.02 outstanding for a partial dispute.')
        body = (f"We dispute CAD ${amount:,.2f} of invoice {number} because some of the cartons were damaged. "
                "The rest of the invoice is undisputed.")
    else:
        body = {
            "promise": f"We expect to pay invoice {number} on {target}.",
            "delay": f"We cannot pay invoice {number} on time. We expect to pay on {target}.",
            "dispute": f"We dispute invoice {number} because the delivered cartons were damaged. Please contact us.",
            "remittance": f"We sent the bank transfer for invoice {number} on {as_of}. Please confirm when it arrives.",
        }[scenario]
    msg = EmailMessage()
    msg["From"], msg["To"] = sender, business_email
    msg["Subject"] = f"Invoice {number} update"
    msg["Date"] = format_datetime(datetime.combine(as_of, time(12), ZoneInfo("America/Toronto")))
    msg.set_content(body)
    return msg


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", required=True, type=date.fromisoformat)
    parser.add_argument("--invoice", required=True, help="Invoice number")
    parser.add_argument("--scenario", required=True, choices=get_args(DemoEmailScenario))
    args = parser.parse_args()
    load_dotenv()
    balance = db.get_current_balance()
    if not balance or balance["date"] != args.as_of.isoformat():
        raise SystemExit("Accounting snapshot date must match --as-of; historical state is not reconstructed.")
    invoice = next((i for i in db.get_unpaid_invoices() if i["invoice_number"] == args.invoice), None)
    if not invoice:
        raise SystemExit("Invoice not found among open invoices in the current snapshot.")
    customer = db.get_customer(invoice["customer_id"])
    if not customer:
        raise SystemExit("Invoice customer not found.")
    business = os.getenv("BUSINESS_EMAIL", "northboundbox@gmail.com")
    message = build_message(invoice, customer, business, args.as_of, args.scenario)
    with smtplib.SMTP("127.0.0.1", 1025, timeout=10) as smtp:
        smtp.send_message(message)
    print("Synthetic message submitted to local SMTP on port 1025.")


if __name__ == "__main__":
    main()
