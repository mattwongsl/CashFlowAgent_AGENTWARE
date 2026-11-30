"""Incident injector: drop realistic problems into a HEALTHY Northbound, as new data arriving today.

Each incident only creates what would really arrive on the day it happens: an email in the inbox, a
new bill, a new order. Nothing tells the agent "an incident happened"; it must notice it through the
normal flow (email filter -> signals -> forecast -> gaps -> fixes). Ground truth (what was injected,
which rows it created, what a perfect email reader would extract) goes to the `incidents` table,
which only scoring, clean-up and the forecast's explicit oracle mode may read.

    inject(["late_payment", "breakdown"])          # scripted
    inject_random(3, seed=7)                        # random mix, reproducible by seed

Admin tooling: writes with psycopg directly (like seed/ and db/).
"""
from __future__ import annotations

import json
import random
from uuid import uuid4
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any, Callable
from zoneinfo import ZoneInfo

from seed import scenario as S

TZ = ZoneInfo(S.TIMEZONE)
Row = dict[str, Any]

KINDS = {
    "late_payment": "Big customer pays late",
    "dispute": "Customer dispute",
    "customer_bust": "Customer goes bust",
    "price_hike": "Supplier price increase",
    "breakdown": "Equipment breakdown",
    "rush_order": "Big rush order",
    "tax_surprise": "Tax reassessment",
    "lost_customer": "Customer switches supplier",
}
# Random mode: how often each kind is picked (late payments and breakdowns are the common ones).
WEIGHTS = {"late_payment": 3, "dispute": 2, "breakdown": 2, "rush_order": 2, "tax_surprise": 1,
           "price_hike": 1, "lost_customer": 1, "customer_bust": 1}
# Scripted scenarios: the same problems every time, so the rehearsal is reliable.
SCENARIOS = {
    # demo: FreshMart pays late, the press breaks and CRA sends a reassessment: a cash gap the agent can
    # close without borrowing (tuned on a fresh healthy seed: ~20% risk -> ~9% with non-bank fixes)
    "demo": [("late_payment", {"customer": "FreshMart", "delay_days": 55}),
             ("breakdown", {"amount": 30000, "due_in": 9}),
             ("tax_surprise", {"amount": 18000, "due_in": 30})],
    # demo3: the hard case: same kinds, bigger repair and tax bill; needs the overdraft on top of other fixes
    "demo3": [("late_payment", {"customer": "FreshMart", "delay_days": 55}),
              ("breakdown", {"amount": 34000, "due_in": 9}),
              ("tax_surprise", {"amount": 20000, "due_in": 30})],
}


def _money(x: float) -> str:
    return f"${x:.2f}"            # plain digits: the email validator compares amounts literally


@dataclass
class World:
    today: date
    customers: list[Row]
    suppliers: list[Row]
    open_invoices: list[Row]
    next_invoice_no: int
    rng: random.Random
    used_invoices: set[int] = field(default_factory=set)
    used_customers: set[int] = field(default_factory=set)
    n_injected: int = 0

    def customer(self, cid: int) -> Row:
        return next(c for c in self.customers if c["id"] == cid)

    def supplier(self, category: str) -> Row:
        return next(s for s in self.suppliers if s["category"] == category)

    def received_at(self) -> str:
        t = time(self.rng.randint(8, 16), self.rng.randint(0, 59), self.rng.randint(0, 59))
        return datetime.combine(self.today, t, TZ).isoformat()

    def message_id(self, domain: str) -> str:
        return f"<{self.rng.getrandbits(64):016x}.{self.rng.randint(1000, 9999)}@{domain}>"


@dataclass
class Incident:
    id: str
    kind: str
    title: str
    severity: str
    params: Row
    emails: list[Row] = field(default_factory=list)
    bills: list[Row] = field(default_factory=list)
    purchase_orders: list[Row] = field(default_factory=list)
    invoices: list[Row] = field(default_factory=list)
    expected_signals: list[Row] = field(default_factory=list)
    summary: str = ""


def load_world(conn, rng: random.Random) -> World:
    q = lambda sql: [dict(zip([d.name for d in cur.description], r)) for cur in [conn.execute(sql)] for r in cur.fetchall()]
    today = conn.execute("select max(date) from bank_balance").fetchone()[0]
    customers = q("select id, name, contact_name, email, ap_email, email_domain, payment_terms_days, is_large_company, "
                  "vendor_number from customers order by id")
    suppliers = q("select id, name, contact_name, email, email_domain, category, payment_terms_days from suppliers order by id")
    open_inv = q("select i.id, i.invoice_number, i.customer_id, i.amount - coalesce(i.amount_paid, 0) as outstanding, "
                 "i.due_date, i.issued_date, i.status, p.po_number from invoices i "
                 "left join purchase_orders p on p.id = i.purchase_order_id "
                 "where i.status in ('sent', 'overdue', 'partially_paid') order by i.id")
    for r in open_inv:
        r["outstanding"] = float(r["outstanding"])
    top = conn.execute("select max(substring(invoice_number from 4)::int) from invoices").fetchone()[0] or 24000
    return World(today, customers, suppliers, open_inv, top + 1, rng)


def _email(w: World, inc_id: str, *, sender: Row | str, name: str | None, subject: str, body: str,
           category: str, invoice_id: int | None = None, promised: date | None = None,
           disputed: float | None = None, attachments: list[str] | None = None, labels: list[str] | None = None) -> Row:
    address = sender if isinstance(sender, str) else (sender.get("ap_email") or sender["email"])
    domain = address.split("@")[-1]
    mid = w.message_id(domain)
    return {"message_id": mid, "thread_id": mid, "source": "seed", "from_name": name, "from_address": address,
            "to_address": S.INBOX, "cc": None, "subject": subject, "body_text": body,
            "has_attachment": bool(attachments), "attachment_names": attachments or None,
            "received_at": w.received_at(), "in_reply_to": None, "labels": labels or ["INBOX"],
            "visible": True, "held_back": False, "gt_category": category, "gt_invoice_id": invoice_id,
            "gt_promised_date": promised, "gt_disputed_amount": disputed, "gt_story": inc_id}


def _pick_invoice(w: World, *, customer: str | None = None, min_amount: float = 0, prefer_slow: bool = False) -> Row:
    cands = [i for i in w.open_invoices if i["id"] not in w.used_invoices and i["outstanding"] >= min_amount
             and i["customer_id"] not in w.used_customers]
    if customer:
        cands = [i for i in cands if w.customer(i["customer_id"])["name"].lower().startswith(customer.lower())] or cands
    if not cands:
        cands = [i for i in w.open_invoices if i["id"] not in w.used_invoices]
    if prefer_slow:
        cands.sort(key=lambda i: (-(w.customer(i["customer_id"])["is_large_company"] or False), -i["outstanding"]))
        cands = cands[:4]
    inv = cands[0] if customer else w.rng.choice(cands)
    w.used_invoices.add(inv["id"])
    w.used_customers.add(inv["customer_id"])
    return inv


def _sig(c: Row) -> str:
    return f"\n\nRegards,\n\n{c.get('contact_name') or 'Accounts Payable'}\n{c['name']}"


# ----------------------------------------------------------------------------- the incidents

def late_payment(w: World, inc_id: str, p: Row) -> Incident:
    inv = _pick_invoice(w, customer=p.get("customer"), min_amount=p.get("min_amount", 15000), prefer_slow=True)
    c = w.customer(inv["customer_id"])
    delay = int(p.get("delay_days") or w.rng.randint(30, 55))
    new_date = max(inv["due_date"], w.today) + timedelta(days=delay)
    body = (f"Good morning,\n\nPlease note that our supplier payment cycle has moved. Invoice {inv['invoice_number']} "
            f"has been rescheduled.\n\nWe will pay invoice {inv['invoice_number']} ({_money(inv['outstanding'])}) on "
            f"{new_date.isoformat()}.\n\nThis date is final and cannot be expedited." + _sig(c))
    e = _email(w, inc_id, sender=c, name=f"{c['name']} AP", subject=f"Payment cycle change – Invoice {inv['invoice_number']}",
               body=body, category="payment_promise", invoice_id=inv["id"], promised=new_date)
    return Incident(inc_id, "late_payment", f"{c['name']} delays {inv['invoice_number']} to {new_date}",
                    "solvable" if inv["outstanding"] < 45000 else "hard",
                    {"invoice": inv["invoice_number"], "amount": inv["outstanding"], "due_date": str(inv["due_date"]),
                     "new_date": str(new_date), "delay_days": delay}, emails=[e],
                    expected_signals=[{"type": "promise", "invoice_number": inv["invoice_number"],
                                       "promised_date": new_date.isoformat()}],
                    summary=f"email: {c['name']} will pay {inv['invoice_number']} ({_money(inv['outstanding'])}) on {new_date}")


def dispute(w: World, inc_id: str, p: Row) -> Incident:
    inv = _pick_invoice(w, customer=p.get("customer"), min_amount=p.get("min_amount", 6000))
    c = w.customer(inv["customer_id"])
    share = float(p.get("share") or w.rng.uniform(0.3, 0.6))
    amount = round(inv["outstanding"] * share, 2)
    body = (f"Hello,\n\nWe dispute invoice {inv['invoice_number']}. Part of the delivery was misprinted (wrong artwork "
            f"version) and cannot be used.\n\nAmount in dispute: {_money(amount)}. We will pay the undisputed balance "
            f"once a credit note for {_money(amount)} is issued." + _sig(c))
    e = _email(w, inc_id, sender=c, name=c.get("contact_name"), subject=f"Dispute – invoice {inv['invoice_number']}",
               body=body, category="dispute", invoice_id=inv["id"], disputed=amount,
               attachments=["misprint_photos.zip"])
    return Incident(inc_id, "dispute", f"{c['name']} disputes {_money(amount)} of {inv['invoice_number']}", "solvable",
                    {"invoice": inv["invoice_number"], "amount": inv["outstanding"], "disputed": amount}, emails=[e],
                    expected_signals=[{"type": "dispute", "invoice_number": inv["invoice_number"], "disputed_amount": amount}],
                    summary=f"email: dispute of {_money(amount)} on {inv['invoice_number']}")


def customer_bust(w: World, inc_id: str, p: Row) -> Incident:
    exposure: dict[int, float] = {}
    for i in w.open_invoices:
        if i["customer_id"] not in w.used_customers:
            exposure[i["customer_id"]] = exposure.get(i["customer_id"], 0) + i["outstanding"]
    cands = [cid for cid, x in exposure.items() if x >= 8000] or list(exposure)
    cid = w.rng.choice(cands) if not p.get("customer") else next(
        c["id"] for c in w.customers if c["name"].lower().startswith(p["customer"].lower()))
    w.used_customers.add(cid)
    c = w.customer(cid)
    body = (f"To our suppliers,\n\n{c['name']} has today filed for creditor protection and entered administration. "
            f"All payments to suppliers are suspended until further notice. A monitor has been appointed and will "
            f"contact creditors about outstanding invoices.\n\nWe regret the inconvenience." + _sig(c))
    e = _email(w, inc_id, sender=c, name=f"{c['name']} (in administration)",
               subject=f"Notice to creditors – {c['name']}", body=body, category="customer_other")
    owed = exposure.get(cid, 0.0)
    return Incident(inc_id, "customer_bust", f"{c['name']} enters administration (${owed:,.0f} owed)",
                    "hard" if owed > 40000 else "solvable", {"customer_id": cid, "customer": c["name"], "owed": owed},
                    emails=[e], expected_signals=[{"type": "insolvency", "customer_id": cid}],
                    summary=f"email: {c['name']} in administration; ${owed:,.0f} of open invoices at risk")


def price_hike(w: World, inc_id: str, p: Row) -> Incident:
    s = w.supplier(p.get("supplier_category", "linerboard"))
    pct = float(p.get("pct") or round(w.rng.uniform(0.08, 0.15), 2))
    eff = date(w.today.year + (w.today.month == 12), w.today.month % 12 + 1, 1)
    body = (f"Dear customer,\n\nDue to higher fibre and energy costs, our linerboard prices increase by "
            f"{pct:.0%} on all orders from {eff.isoformat()}. Current orders are not affected.\n\nThank you for your "
            f"understanding.\n\n{s.get('contact_name') or 'Sales'}\n{s['name']}")
    e = _email(w, inc_id, sender=s["email"], name=s["name"], subject=f"Price increase effective {eff.isoformat()}",
               body=body, category="supplier")
    return Incident(inc_id, "price_hike", f"{s['name']} +{pct:.0%} from {eff}", "solvable",
                    {"supplier": s["name"], "pct": pct, "effective_date": str(eff)}, emails=[e],
                    expected_signals=[{"type": "price_change", "category": "raw_materials", "pct": pct,
                                       "effective_date": eff.isoformat()}],
                    summary=f"email: linerboard +{pct:.0%} from {eff}")


def breakdown(w: World, inc_id: str, p: Row) -> Incident:
    s = w.supplier("maintenance")
    amount = float(p.get("amount") or round(w.rng.uniform(15000, 30000), -2))
    due = w.today + timedelta(days=int(p.get("due_in") or w.rng.randint(7, 14)))
    ref = f"EM-{w.rng.randint(10000, 99999)}"
    bill = {"supplier_id": s["id"], "category": "maintenance", "description": "Emergency repair – flexo press main drive",
            "reference": ref, "amount": amount, "bill_date": w.today, "due_date": due, "scheduled_pay_date": due,
            "is_recurring": False, "is_movable": True}
    body = (f"Hi,\n\nFollowing yesterday's emergency call-out, please find attached invoice {ref} for the main drive "
            f"rebuild on your flexo press (parts and 3 technicians, 2 days).\n\nAmount: {_money(amount)}. "
            f"Due {due.isoformat()}.\n\n{s.get('contact_name') or 'Service'}\n{s['name']}")
    e = _email(w, inc_id, sender=s["email"], name=s["name"], subject=f"Invoice {ref} – emergency repair",
               body=body, category="supplier", attachments=[f"{ref}.pdf"])
    return Incident(inc_id, "breakdown", f"Flexo press repair {_money(amount)} due {due}",
                    "solvable" if amount <= 32000 else "hard", {"amount": amount, "due_date": str(due), "reference": ref},
                    emails=[e], bills=[bill], summary=f"bill: emergency repair {_money(amount)} due {due}")


def rush_order(w: World, inc_id: str, p: Row) -> Incident:
    cands = [c for c in w.customers if c["id"] not in w.used_customers and (c["payment_terms_days"] or 30) <= 45]
    c = w.rng.choice(cands)
    w.used_customers.add(c["id"])
    total = float(p.get("amount") or round(w.rng.uniform(50000, 85000), -2))
    subtotal = round(total / (1 + S.HST_RATE), 2)
    ship = w.today + timedelta(days=int(p.get("ship_in") or w.rng.randint(7, 10)))
    terms = c["payment_terms_days"] or 30
    materials = round(total * float(p.get("materials_share") or 0.45), -2)
    s = w.supplier("linerboard")
    po_number = f"RUSH-{w.rng.randint(1000, 9999)}"
    number = f"NB-{w.next_invoice_no}"
    w.next_invoice_no += 1
    po = {"po_number": po_number, "customer_id": c["id"], "order_date": w.today, "requested_ship_date": ship,
          "status": "approved"}
    inv = {"invoice_number": number, "customer_id": c["id"], "subtotal": subtotal, "hst": round(total - subtotal, 2),
           "amount": total, "issued_date": ship, "due_date": ship + timedelta(days=terms), "status": "draft",
           "amount_paid": 0.0}
    bill = {"supplier_id": s["id"], "category": "raw_materials", "description": f"Linerboard for rush order {po_number} (paid up front)",
            "reference": f"PF{w.rng.randint(100000, 999999)}", "amount": materials, "bill_date": w.today,
            "due_date": w.today + timedelta(days=int(p.get("materials_due_in") or w.rng.randint(5, 10))),
            "scheduled_pay_date": None, "is_recurring": False, "is_movable": False}
    bill["scheduled_pay_date"] = bill["due_date"]
    body = (f"Hi,\n\nWe have a large promotion coming up and need {total / 0.55:,.0f} units of our printed shippers. "
            f"Please treat PO {po_number} as a rush: we need delivery by {ship.isoformat()}. Order value "
            f"{_money(total)} incl. HST, usual terms.\n\nThanks!" + _sig(c))
    e = _email(w, inc_id, sender=c["email"], name=c.get("contact_name"), subject=f"RUSH – PO {po_number}",
               body=body, category="customer_other", attachments=[f"{po_number}.pdf"])
    return Incident(inc_id, "rush_order", f"{c['name']} rush order {_money(total)}, materials {_money(materials)} up front",
                    "solvable", {"customer": c["name"], "amount": total, "ship_date": str(ship), "materials": materials,
                                 "invoice_number": number, "po_number": po_number},
                    emails=[e], purchase_orders=[po], invoices=[inv], bills=[bill],
                    summary=f"order: {_money(total)} shipping {ship}, paid ~{ship + timedelta(days=terms)}; "
                            f"materials {_money(materials)} due {bill['due_date']}")


def tax_surprise(w: World, inc_id: str, p: Row) -> Incident:
    amount = float(p.get("amount") or round(w.rng.uniform(12000, 25000), -2))
    due = w.today + timedelta(days=int(p.get("due_in") or 30))
    bill = {"supplier_id": None, "category": "hst", "description": "CRA notice of reassessment – HST, prior year",
            "reference": f"CRA-RA-{w.rng.randint(100000, 999999)}", "amount": amount, "bill_date": w.today,
            "due_date": due, "scheduled_pay_date": due, "is_recurring": False, "is_movable": False}
    body = (f"Notice of reassessment\n\nBusiness: Northbound Box & Print Ltd.\nProgram: GST/HST\n\nFollowing review, "
            f"an amount of {_money(amount)} is payable. Payment is due by {due.isoformat()}.\n\nCanada Revenue Agency")
    e = _email(w, inc_id, sender="notification@cra-arc.gc.ca", name="Canada Revenue Agency",
               subject="Notice of reassessment – GST/HST", body=body, category="supplier",
               labels=["INBOX", "CATEGORY_UPDATES"])
    return Incident(inc_id, "tax_surprise", f"CRA reassessment {_money(amount)} due {due}", "solvable",
                    {"amount": amount, "due_date": str(due)}, emails=[e], bills=[bill],
                    summary=f"bill: CRA reassessment {_money(amount)} due {due}")


def lost_customer(w: World, inc_id: str, p: Row) -> Incident:
    cands = [c for c in w.customers if c["id"] not in w.used_customers and not c["is_large_company"]]
    c = next((x for x in cands if p.get("customer") and x["name"].lower().startswith(p["customer"].lower())),
             None) or w.rng.choice(cands)
    w.used_customers.add(c["id"])
    body = (f"Hi,\n\nThanks for all your work this year. After a review we have decided to move our packaging to "
            f"another supplier. We'll finish the orders already confirmed with you, but won't be placing new ones."
            + _sig(c))
    e = _email(w, inc_id, sender=c["email"], name=c.get("contact_name"), subject="Supplier change",
               body=body, category="customer_other")
    return Incident(inc_id, "lost_customer", f"{c['name']} switches supplier", "solvable",
                    {"customer_id": c["id"], "customer": c["name"]}, emails=[e],
                    expected_signals=[{"type": "customer_lost", "customer_id": c["id"]}],
                    summary=f"email: {c['name']} will stop ordering after current orders")


BUILDERS: dict[str, Callable[[World, str, Row], Incident]] = {
    "late_payment": late_payment, "dispute": dispute, "customer_bust": customer_bust, "price_hike": price_hike,
    "breakdown": breakdown, "rush_order": rush_order, "tax_surprise": tax_surprise, "lost_customer": lost_customer}


# ----------------------------------------------------------------------------- writing

def _insert(conn, table: str, row: Row) -> int:
    cols = list(row)
    return conn.execute(f"insert into {table} ({', '.join(cols)}) values ({', '.join(['%s'] * len(cols))}) returning id",
                        [row[c] for c in cols]).fetchone()[0]


def _write(conn, inc: Incident, w: World, mode: str, seed: int | None) -> None:
    affected: Row = {"bill_ids": [], "invoice_ids": [], "purchase_order_ids": [], "email_message_ids": []}
    po_ids = [_insert(conn, "purchase_orders", po) for po in inc.purchase_orders]
    affected["purchase_order_ids"] = po_ids
    for inv in inc.invoices:
        row = {**inv, "purchase_order_id": po_ids[0] if po_ids else None, "seed_status": inv["status"],
               "seed_paid_date": None, "seed_amount_paid": 0.0}
        affected["invoice_ids"].append(_insert(conn, "invoices", row))
    for b in inc.bills:
        row = {**b, "seed_scheduled_pay_date": b["scheduled_pay_date"], "seed_paid_date": None}
        affected["bill_ids"].append(_insert(conn, "bills", row))
    for e in inc.emails:
        _insert(conn, "emails", e)
        affected["email_message_ids"].append(e["message_id"])
    conn.execute("insert into incidents (id, kind, title, as_of, mode, seed, severity, params, affected, "
                 "expected_signals, notes) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                 (inc.id, inc.kind, inc.title, w.today, mode, seed, inc.severity, json.dumps(inc.params, default=str),
                  json.dumps(affected), json.dumps(inc.expected_signals, default=str), inc.summary))
    conn.execute("notify pgrst, 'reload schema'")


def inject(plan: list[tuple[str, Row]], *, mode: str = "scripted", seed: int | None = None, dry_run: bool = False) -> list[Incident]:
    """Inject each (kind, params) as today's new data. Returns the incidents (ground truth)."""
    from db.connection import get_connection
    with get_connection() as conn:
        existing = conn.execute("select count(*) from incidents").fetchone()[0]
        # same seed + same database state -> same incidents; a second run never reuses message ids
        rng = random.Random(f"{seed if seed is not None else S.SEED + 99}:{existing}")
        w = load_world(conn, rng)
        # don't hit the same invoice/customer twice across separate injector runs
        for (params,) in conn.execute("select params from incidents").fetchall():
            for inv in w.open_invoices:
                if params and params.get("invoice") == inv["invoice_number"]:
                    w.used_invoices.add(inv["id"])
                    w.used_customers.add(inv["customer_id"])
        out = []
        for k, (kind, params) in enumerate(plan, start=existing + 1):
            if kind not in BUILDERS:
                raise ValueError(f"unknown incident kind {kind!r}; choose from {sorted(BUILDERS)}")
            inc = BUILDERS[kind](w, f"inc-{w.today:%Y%m%d}-{k:02d}-{kind}", dict(params or {}))
            if not dry_run:
                _write(conn, inc, w, mode, seed)
            out.append(inc)
        if not dry_run and any(inc.bills or inc.invoices for inc in out):
            # One durable work item per injection transaction, with no seed ground truth.
            trigger = 'bill' if any(inc.bills for inc in out) else 'invoice_change'
            conn.execute("insert into seed_forecast_queue(event_id,trigger,business_date) "
                         "values (%s,%s,(now() at time zone 'America/Toronto')::date)",
                         (f'seed-change:{uuid4()}', trigger))
        if dry_run:
            conn.rollback()
    return out


def random_plan(n: int, seed: int) -> list[tuple[str, Row]]:
    """n distinct incident kinds, weighted; sizes and timing are drawn when they are built (same seed)."""
    rng = random.Random(seed)
    kinds, weights = list(WEIGHTS), list(WEIGHTS.values())
    chosen: list[str] = []
    while len(chosen) < min(n, len(kinds)):
        k = rng.choices(kinds, weights=weights)[0]
        if k not in chosen:
            chosen.append(k)
    return [(k, {}) for k in chosen]


def inject_random(n: int, seed: int, *, dry_run: bool = False) -> list[Incident]:
    return inject(random_plan(n, seed), mode="random", seed=seed, dry_run=dry_run)
