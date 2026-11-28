"""Small hand-made snapshot for offline forecast tests (no database).

as_of = 2026-01-10. Three customers: an on-time payer (Alpha, 10 paid invoices ~2 days late), a
slow payer (Bravo, 8 paid invoices ~30 days late) and a large new customer with no history (Gamma).
Payroll is non-movable on days 7, 21 and 35; a movable supplier bill is scheduled on day 5 but due
on day 25 (a free fix). A cash dip around day 35 (before Gamma pays) makes the risk numbers move (P(shortfall) is mid-range).
"""
from __future__ import annotations

import copy
from datetime import date, timedelta

AS_OF = date(2026, 1, 10)


def d(days: int) -> str:
    return (AS_OF + timedelta(days=days)).isoformat()


def make_snapshot(**overrides) -> dict:
    paid = []
    for k in range(10):
        due = -200 + 15 * k
        paid.append({"invoice_number": f"A-{k}", "customer_id": 1, "due_date": d(due), "paid_date": d(due + 2 + (k % 3) - 1),
                     "days_late": 2 + (k % 3) - 1})
    for k in range(8):
        due = -220 + 20 * k
        late = 30 + (k % 4) * 2 - 3
        paid.append({"invoice_number": f"B-{k}", "customer_id": 2, "due_date": d(due), "paid_date": d(due + late),
                     "days_late": late})
    invoice_history = [{"id": 900 + k, "invoice_number": f"H-{k}", "customer_id": 1 + (k % 2), "issued_date": d(-180 + 9 * k),
                        "due_date": d(-150 + 9 * k), "amount": 9000.0 + 500 * (k % 5), "paid_date": d(-148 + 9 * k),
                        "amount_paid": 9000.0} for k in range(20)]
    snap = {
        "as_of": AS_OF.isoformat(),
        "balance": {"date": AS_OF.isoformat(), "balance": 62000.0},
        "customers": [
            {"id": 1, "name": "Alpha Co", "payment_terms_days": 30, "is_large_company": False},
            {"id": 2, "name": "Bravo Ltd", "payment_terms_days": 30, "is_large_company": False},
            {"id": 3, "name": "Gamma Inc", "payment_terms_days": 45, "is_large_company": True},
        ],
        "customer_stats": {
            1: {"n_paid": 10, "avg_days_late": 2.0, "std_days_late": 0.8, "payment_terms_days": 30},
            2: {"n_paid": 8, "avg_days_late": 30.0, "std_days_late": 2.3, "payment_terms_days": 30},
            3: {"n_paid": 0, "avg_days_late": None, "std_days_late": None, "payment_terms_days": 45},
        },
        "paid_invoice_history": paid,
        "unpaid_invoices": [
            {"id": 101, "invoice_number": "NB-101", "customer_id": 1, "customer_name": "Alpha Co", "issued_date": d(-20),
             "due_date": d(10), "amount": 20000.0, "amount_paid": 0.0, "amount_outstanding": 20000.0, "status": "sent",
             "payment_terms_days": 30},
            {"id": 102, "invoice_number": "NB-102", "customer_id": 2, "customer_name": "Bravo Ltd", "issued_date": d(-50),
             "due_date": d(-20), "amount": 30000.0, "amount_paid": 0.0, "amount_outstanding": 30000.0, "status": "overdue",
             "payment_terms_days": 30},
            {"id": 103, "invoice_number": "NB-103", "customer_id": 3, "customer_name": "Gamma Inc", "issued_date": d(-5),
             "due_date": d(40), "amount": 40000.0, "amount_paid": 0.0, "amount_outstanding": 40000.0, "status": "sent",
             "payment_terms_days": 45},
            {"id": 104, "invoice_number": "NB-104", "customer_id": 2, "customer_name": "Bravo Ltd", "issued_date": d(-10),
             "due_date": d(20), "amount": 12000.0, "amount_paid": 4000.0, "amount_outstanding": 8000.0,
             "status": "partially_paid", "payment_terms_days": 30},
        ],
        "order_book": [
            {"id": 201, "invoice_number": "NB-201", "customer_id": 1, "customer_name": "Alpha Co", "issued_date": d(30),
             "due_date": d(60), "amount": 15000.0, "payment_terms_days": 30},
        ],
        "upcoming_bills": [
            {"id": 301, "supplier_id": None, "category": "wages", "amount": 30000.0, "bill_date": d(7), "due_date": d(7),
             "scheduled_pay_date": d(7), "is_movable": False, "is_recurring": True, "description": "payroll"},
            {"id": 302, "supplier_id": None, "category": "wages", "amount": 30000.0, "bill_date": d(21), "due_date": d(21),
             "scheduled_pay_date": d(21), "is_movable": False, "is_recurring": True, "description": "payroll"},
            {"id": 303, "supplier_id": None, "category": "wages", "amount": 30000.0, "bill_date": d(35), "due_date": d(35),
             "scheduled_pay_date": d(35), "is_movable": False, "is_recurring": True, "description": "payroll"},
            {"id": 304, "supplier_id": 7, "category": "raw_materials", "amount": 15000.0, "bill_date": d(-10),
             "due_date": d(25), "scheduled_pay_date": d(5), "is_movable": True, "is_recurring": False,
             "description": "linerboard", "supplier_name": "Mill Co"},
            {"id": 305, "supplier_id": None, "category": "rent", "amount": 5000.0, "bill_date": d(-5), "due_date": d(1),
             "scheduled_pay_date": d(-2), "is_movable": False, "is_recurring": True, "description": "rent (late)"},
        ],
        "unpaid_bills": [],
        "bill_history": [],
        "invoice_history": invoice_history,
        "known_orders": None,
        "bank_transactions": [],
        "credit_facilities": [
            {"type": "overdraft", "provider": "Bank", "limit_amount": 50000.0, "annual_rate": 0.095, "fee_pct": None},
            {"type": "invoice_finance", "provider": "Fin", "limit_amount": 120000.0, "annual_rate": None, "fee_pct": 0.025},
            {"type": "early_payment_discount", "provider": None, "limit_amount": None, "annual_rate": None, "fee_pct": 0.02},
        ],
    }
    snap.pop("known_orders")
    snap.update(copy.deepcopy(overrides))
    return snap
