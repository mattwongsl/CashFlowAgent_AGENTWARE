"""Send one template-based customer message to local Mailpit.

The current accounting snapshot must match the requested simulation date.
No hidden seed outcomes or ground-truth fields are read.
"""
import argparse
import smtplib
from datetime import date, timedelta
from email.message import EmailMessage
from email.utils import format_datetime
from datetime import datetime, time
from zoneinfo import ZoneInfo
import os
from dotenv import load_dotenv
from app import db


def build_message(invoice, customer, business_email, as_of, scenario):
    """Render a synthetic scenario from an already-issued open invoice."""
    if date.fromisoformat(invoice["issued_date"]) > as_of:
        raise ValueError("Invoice was not issued by the simulated date")
    sender = customer.get("ap_email") or customer.get("email")
    if not sender:
        raise ValueError("Customer has no contact address")
    number = invoice["invoice_number"]
    target = (as_of + timedelta(days=7)).isoformat()
    bodies = {
        "promise": f"We expect to pay invoice {number} on {target}.",
        "delay": f"We cannot pay invoice {number} on time. We expect to pay on {target}.",
        "dispute": f"We dispute invoice {number} because the delivered cartons were damaged. Please contact us.",
    }
    msg = EmailMessage()
    msg["From"], msg["To"] = sender, business_email
    msg["Subject"] = f"Invoice {number} update"
    msg["Date"] = format_datetime(datetime.combine(as_of, time(12), ZoneInfo("America/Toronto")))
    msg.set_content(bodies[scenario])
    return msg


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", required=True, type=date.fromisoformat)
    parser.add_argument("--invoice", required=True, help="Invoice number")
    parser.add_argument("--scenario", required=True, choices=("promise", "delay", "dispute"))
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
