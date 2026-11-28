"""Generate the seeded inbox (last 60 days) for the accounts mailbox.

Every email references real rows from the accounting dataset (customers, contacts, invoices,
PO numbers, bills, amounts). Ground truth goes in gt_* fields, which only the scorer may read.
"""
from __future__ import annotations

import random
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from faker import Faker

from seed import email_templates as T
from seed import scenario as S

TZ = ZoneInfo(S.TIMEZONE)
ONE = timedelta(days=1)
Row = dict[str, Any]


# ----------------------------------------------------------------------------- helpers

def weekday_on_or_after(d: date) -> date:
    while d.weekday() >= 5:
        d += ONE
    return d


def weekday_on_or_before(d: date) -> date:
    while d.weekday() >= 5:
        d -= ONE
    return d


def friday_of_next_week(d: date) -> date:
    return d + timedelta(days=(4 - d.weekday()) % 7 + 7) if d.weekday() <= 4 else d + timedelta(days=(4 - d.weekday()) % 7)


def season(d: date) -> str:
    return {12: "winter", 1: "winter", 2: "winter", 3: "spring", 4: "spring", 5: "spring",
            6: "summer", 7: "summer", 8: "summer"}.get(d.month, "fall")


class Inbox:
    """Collects emails with temporary keys; `finalise` assigns ids in received order."""

    def __init__(self, rng: random.Random):
        self.rng = rng
        self.items: list[Row] = []
        self.start = S.TODAY - timedelta(days=S.EMAIL_HISTORY_DAYS)

    def when(self, d: date, kind: str = "business") -> datetime:
        r = self.rng
        if kind == "business":
            h, m = r.choice([7, 8, 8, 9, 9, 10, 10, 11, 11, 13, 13, 14, 14, 15, 15, 16, 16, 17]), r.randint(0, 59)
        elif kind == "auto":
            h, m = r.choice([0, 1, 2, 3, 4, 5, 6, 6, 7, 12, 18, 21, 23]), r.randint(0, 59)
        else:
            h, m = r.randint(6, 22), r.randint(0, 59)
        return datetime.combine(d, time(h, m, r.randint(0, 59)), TZ)

    def add(self, *, d: date | datetime, from_name: str, from_address: str, subject: str, body: str,
            category: str, attachments: list[str] | None = None, to: str = S.INBOX, cc: str | None = None,
            labels: list[str] | None = None, invoice_id: int | None = None, promised: date | None = None,
            disputed: float | None = None, story: str | None = None, held: bool = False,
            parent: Row | None = None, kind: str = "business") -> Row:
        ts = d if isinstance(d, datetime) else self.when(d, kind)
        if parent is not None and ts <= parent["received_at"]:
            ts = parent["received_at"] + timedelta(minutes=self.rng.randint(25, 300))
        item = {
            "key": len(self.items), "parent": parent, "root": parent["root"] if parent else None,
            "from_name": from_name, "from_address": from_address.lower(), "to_address": to, "cc": cc,
            "subject": subject, "body_text": body, "has_attachment": bool(attachments),
            "attachment_names": attachments or None, "received_at": ts, "labels": labels or ["INBOX"],
            "visible": not held, "held_back": held, "gt_category": category, "gt_invoice_id": invoice_id,
            "gt_promised_date": promised, "gt_disputed_amount": round(disputed, 2) if disputed else None,
            "gt_story": story,
        }
        if item["root"] is None:
            item["root"] = item
        self.items.append(item)
        return item

    def day_counts(self) -> dict[date, int]:
        out: dict[date, int] = {}
        for it in self.items:
            out[it["received_at"].date()] = out.get(it["received_at"].date(), 0) + 1
        return out

    def finalise(self) -> list[Row]:
        self.items.sort(key=lambda e: (e["received_at"], e["key"]))
        for n, it in enumerate(self.items, start=1):
            it["message_id"] = f"<seed-{n:05d}@northboundbox.local>"
        rows = []
        for n, it in enumerate(self.items, start=1):
            rows.append({
                "id": n, "message_id": it["message_id"], "thread_id": it["root"]["message_id"], "source": "seed",
                "from_name": it["from_name"], "from_address": it["from_address"], "to_address": it["to_address"],
                "cc": it["cc"], "subject": it["subject"], "body_text": it["body_text"],
                "has_attachment": it["has_attachment"], "attachment_names": it["attachment_names"],
                "received_at": it["received_at"], "in_reply_to": it["parent"]["message_id"] if it["parent"] else None,
                "labels": it["labels"], "visible": it["visible"], "held_back": it["held_back"],
                "gt_category": it["gt_category"], "gt_invoice_id": it["gt_invoice_id"],
                "gt_promised_date": it["gt_promised_date"], "gt_disputed_amount": it["gt_disputed_amount"],
                "gt_story": it["gt_story"],
            })
        return rows


# ----------------------------------------------------------------------------- context from accounting data

class World:
    """Indexes over the accounting dataset for email generation."""

    def __init__(self, data: dict[str, Any]):
        self.cfg_by_id = {i: c for i, c in enumerate(S.CUSTOMERS, start=1)}
        self.sup_cfg = {s["key"]: s for s in S.SUPPLIERS}
        self.sup_by_id = {s["id"]: s for s in data["suppliers"]}
        po = {p["id"]: p for p in data["purchase_orders"]}
        lines: dict[int, list[Row]] = {}
        for ln in data["invoice_lines"]:
            lines.setdefault(ln["invoice_id"], []).append(ln)
        self.invoices = []
        for inv in data["invoices"]:
            self.invoices.append({**inv, "po_number": po[inv["purchase_order_id"]]["po_number"],
                                  "lines": lines.get(inv["id"], []), "c": self.cfg_by_id[inv["customer_id"]]})
        self.by_tag = {i["tag"]: i for i in self.invoices if i.get("tag")}
        self.bills = data["bills"]

    def payer(self, c: dict[str, Any]) -> tuple[str, str, str]:
        """(name, title, address) of whoever handles payments at this customer."""
        if c.get("ap"):
            return c["ap"][0], c["ap"][1], c["ap_email"]
        return c["contact"][0], c["contact"][1], c["email"]

    def contact(self, c: dict[str, Any]) -> tuple[str, str, str]:
        return c["contact"][0], c["contact"][1], c["email"]


def sig_for(rng: random.Random, c: dict[str, Any], person: tuple[str, str, str]) -> str:
    return T.signature(rng, person[0], person[1], c["name"], c["phone"], c["address"], person[2],
                       formal=c["tone"] == "formal")


# ----------------------------------------------------------------------------- story emails

def story_emails(box: Inbox, w: World, rng: random.Random, used: set[int]) -> None:
    st = S.STORY
    today = S.TODAY

    # 1a. FreshMart AP tone (visible)
    fm = w.cfg_by_id[next(i for i, c in w.cfg_by_id.items() if c["key"] == "freshmart")]
    big = w.by_tag["freshmart_big"]
    overdue = w.by_tag["freshmart_overdue"]
    ap = w.payer(fm)
    d = weekday_on_or_before(today - timedelta(days=st["freshmart_tone"]["days_ago"]))
    body = (f"Good morning,\n\nThank you for your inquiry regarding invoice {overdue['invoice_number']} "
            f"(PO {overdue['po_number']}).\n\nPlease note that FreshMart Grocers Ltd. processes supplier payments in "
            f"scheduled payment cycles in accordance with our Vendor Agreement. Invoices are paid on Net "
            f"{fm['terms']}-day terms from the date of receipt of a valid, PO-matched invoice and proof of delivery. "
            f"Invoices that are not submitted through the Supplier Portal, or that do not reference a valid PO and "
            f"Vendor Number ({fm['vendor_number']}), will be returned unprocessed.\n\nPayment status can be "
            f"viewed in the Supplier Portal under Accounts Payable > Open Items. We are unable to provide payment "
            f"dates by telephone.\n\nRegards,\n\n{T.signature(rng, ap[0], ap[1], fm['name'], fm['phone'], fm['address'], ap[2], formal=True)}")
    box.add(d=d, from_name=f"{ap[0]} (FreshMart AP)", from_address=ap[2],
            subject=f"RE: Invoice {overdue['invoice_number']} – status inquiry", body=body, category="customer_other",
            invoice_id=overdue["id"], story="1a")

    # 1. FreshMart payment cycle (HELD BACK: the live demo trigger)
    cycle = big["due_date"] + timedelta(days=st["freshmart_cycle"]["late_after_due"])
    cycle += timedelta(days=(3 - cycle.weekday()) % 7)            # FreshMart pays on Thursdays
    d = weekday_on_or_before(today - timedelta(days=st["freshmart_cycle"]["days_ago"]))
    body = (f"Good afternoon,\n\nPer our Vendor Agreement, invoice {big['invoice_number']} (PO {big['po_number']}, "
            f"{T.money(big['amount'])}) has been received and matched.\n\nThe invoice will be processed in our payment "
            f"cycle of {T.d_long(cycle)}, {cycle.year}. Funds are released by EFT on the cycle date; please allow 1–2 "
            f"business days for receipt.\n\nVendor Number: {fm['vendor_number']}\n\nThis date is final and cannot be "
            f"expedited.\n\nRegards,\n\n{T.signature(rng, ap[0], ap[1], fm['name'], fm['phone'], fm['address'], ap[2], formal=True)}")
    box.add(d=d, from_name=f"{ap[0]} (FreshMart AP)", from_address=ap[2],
            subject=f"Payment cycle confirmation – Invoice {big['invoice_number']} – Vendor {fm['vendor_number']}",
            body=body, category="payment_promise", invoice_id=big["id"], promised=cycle, story="1", held=True)
    used.update({big["id"], overdue["id"]})

    # 2. Kindred dispute + Marta's reply
    kc = w.cfg_by_id[w.by_tag["kindred_disputed"]["customer_id"]]
    kin = w.by_tag["kindred_disputed"]
    line = next(l for l in kin["lines"] if l["sku"] == "CTN-SERUM-30-4C")
    wrong = S.KINDRED_DISPUTE["cartons_wrong"]
    credit = round(wrong * line["unit_price"] * (1 + S.HST_RATE), 2)
    d = weekday_on_or_before(today - timedelta(days=st["kindred_dispute"]["days_ago"]))
    ct = w.contact(kc)
    body = (f"Hi Marta and team,\n\nWe've started packing the serum launch from PO {kin['po_number']} (your invoice "
            f"{kin['invoice_number']}) and found a problem: about {wrong:,} of the {S.KINDRED_DISPUTE['cartons_total']:,} "
            f"cartons were printed with the OLD artwork version (v2, the pre-reformulation ingredient list). The "
            f"approved proof was v3. We can't ship those to retailers.\n\nWe've quarantined the {wrong:,} cartons. "
            f"Could you please issue a credit note for that portion – {wrong:,} x ${line['unit_price']:.4f} + HST = "
            f"{T.money(credit)}? We'll pay the balance of the invoice once we have the credit note.\n\nPhotos of both "
            f"versions attached.\n\nThanks,\n{sig_for(rng, kc, ct)}")
    dispute = box.add(d=d, from_name=ct[0], from_address=ct[2], cc=f"{kc['ap_email']}, {S.STAFF['marta']['email']}",
                      subject=f"Wrong artwork on cartons – PO {kin['po_number']} / {kin['invoice_number']}", body=body,
                      category="dispute", invoice_id=kin["id"], disputed=credit, story="2",
                      attachments=["carton_v2_vs_v3.jpg", "quarantine_skid.jpg"])
    reply = (f"Hi Amara,\n\nI'm so sorry about this. Raj is checking the job ticket now – it looks like the plate from "
             f"the previous run was mounted for the first part of the run. We'll confirm the count and get a credit "
             f"note over to you.\n\n{T.staff_signature(rng, 'marta')}{T.quote(dispute)}")
    box.add(d=d + ONE, from_name=S.STAFF["marta"]["name"], from_address=S.STAFF["marta"]["email"], to=ct[2],
            cc=S.INBOX, subject=f"RE: {dispute['subject']}", body=reply, category="customer_other",
            invoice_id=kin["id"], parent=dispute)
    used.add(kin["id"])

    # 3. Northern Harvest onboarding (75-day terms hint)
    nh = w.by_tag["northern_harvest_first"]
    nc = nh["c"]
    ap = w.payer(nc)
    d = weekday_on_or_before(today - timedelta(days=st["northern_harvest_onboarding"]["days_ago"]))
    terms = st["northern_harvest_onboarding"]["their_terms"]
    body = (f"Hello,\n\nWelcome to the Northern Harvest Foods supplier network! We're excited to be working with "
            f"{S.BUSINESS['name'].rstrip('.')}.\n\nTo complete your vendor setup, please return the attached Vendor Setup Form "
            f"(banking details for EFT, HST registration number and a void cheque) within 10 business days. Your vendor "
            f"number is {nc['vendor_number']}; please reference it on all invoices.\n\nWe have received your first "
            f"invoice, {nh['invoice_number']} (PO {nh['po_number']}), and entered it in our system. Please note our "
            f"standard payment terms are {terms} days from invoice receipt, as outlined in the attached Supplier "
            f"Guide.\n\nWelcome aboard,\n\n{T.signature(rng, ap[0], ap[1], nc['name'], nc['phone'], nc['address'], ap[2], formal=True)}")
    box.add(d=d, from_name=ap[0], from_address=ap[2], cc=nc["email"],
            subject=f"Welcome to Northern Harvest Foods – Vendor Setup ({nc['vendor_number']})", body=body,
            category="payment_promise", invoice_id=nh["id"], promised=nh["issued_date"] + timedelta(days=terms),
            story="3", attachments=["Vendor_Setup_Form.pdf", "NHF_Supplier_Guide_2026.pdf"])
    used.add(nh["id"])

    # 4. Hopfield good news
    ha, hb = w.by_tag["hopfield_a"], w.by_tag["hopfield_b"]
    hc = ha["c"]
    d = today - timedelta(days=st["hopfield_early"]["days_ago"])
    if d.weekday() >= 5:
        d = weekday_on_or_before(d)
    if d.weekday() <= 1:
        when_txt, promised = "later this week", d + timedelta(days=3 - d.weekday())
    else:
        when_txt, promised = "early next week", d + timedelta(days=8 - d.weekday())
    ap = w.payer(hc)
    body = (f"Hi Linda!\n\nGood news on our end – cash flow is good after our {season(d)} release, so we'll pay "
            f"{ha['invoice_number']} and {hb['invoice_number']} {when_txt}, ahead of the due dates. EFT as usual.\n\n"
            f"Thanks for always turning our carriers around so fast!\n\n{T.signature(rng, ap[0], ap[1], hc['name'], hc['phone'])}")
    box.add(d=d, from_name=ap[0], from_address=ap[2], subject=f"Paying {ha['invoice_number']} + {hb['invoice_number']} early",
            body=body, category="payment_promise", invoice_id=ha["id"], promised=promised, story="4")
    used.update({ha["id"], hb["id"]})

    # 5. Valley Hardware reminder thread
    v = w.by_tag["valley_overdue"]
    vc = v["c"]
    ap = w.payer(vc)
    vt = st["valley_thread"]
    d1 = weekday_on_or_before(today - timedelta(days=vt["reminder"]))
    subj, body, att = T.reminder_from_linda(rng, v, vc, (d1 - v["due_date"]).days)
    m1 = box.add(d=d1, from_name=S.STAFF["linda"]["name"], from_address=S.STAFF["linda"]["email"], to=ap[2],
                 cc=S.INBOX, subject=subj, body=body, attachments=att, category="customer_other",
                 invoice_id=v["id"], story="5")
    d2 = weekday_on_or_before(today - timedelta(days=vt["vague"]))
    m2 = box.add(d=d2, from_name=ap[0], from_address=ap[2], cc=S.STAFF["linda"]["email"], subject=f"RE: {subj}",
                 body=(f"Hi Linda,\n\nThanks for the reminder. I've passed this along to our controller for approval, it "
                       f"should be sorted shortly.\n\nRegards,\n{sig_for(rng, vc, ap)}{T.quote(m1)}"),
                 category="payment_promise", invoice_id=v["id"], promised=None, story="5", parent=m1)
    d3 = weekday_on_or_before(today - timedelta(days=vt["followup"]))
    m3 = box.add(d=d3, from_name=S.STAFF["linda"]["name"], from_address=S.STAFF["linda"]["email"], to=ap[2],
                 cc=S.INBOX, subject=f"RE: {subj}",
                 body=(f"Hi Donna,\n\nFollowing up on the below – {v['invoice_number']} is now "
                       f"{(d3 - v['due_date']).days} days past due. Could you confirm a payment date?\n\nThanks,\n"
                       f"Linda{T.quote(m2)}"),
                 category="customer_other", invoice_id=v["id"], story="5", parent=m2)
    firm = today + timedelta(days=3)
    firm += timedelta(days=(4 - firm.weekday()) % 7)
    d4 = weekday_on_or_before(today - timedelta(days=vt["firm"]))
    box.add(d=d4, from_name=ap[0], from_address=ap[2], cc=S.STAFF["linda"]["email"], subject=f"RE: {subj}",
            body=(f"Hi Linda,\n\nApologies for the delay. {v['invoice_number']} ({T.money(v['amount'])}) has been approved "
                  f"and will be included in our cheque run on Friday, {T.d_short(firm)}. The cheque will be mailed the "
                  f"same day.\n\nRegards,\n{sig_for(rng, vc, ap)}{T.quote(m3)}"),
            category="payment_promise", invoice_id=v["id"], promised=firm, story="5", parent=m3)
    used.add(v["id"])

    # 6. Maple Leaf owner from personal Gmail: amount but no invoice number
    m = w.by_tag["mapleleaf_overdue"]
    mc = m["c"]
    d = weekday_on_or_before(today - timedelta(days=st["mapleleaf_gmail"]["days_ago"]))
    promised = friday_of_next_week(d)
    amt = f"${round(m['amount']):,}"
    body = (f"hi folks\n\nsorry we're behind on the last order, the {amt} one. been a busy few weeks with the farmers "
            f"market season wrapping up. i'll drop a cheque in the mail by end of next week\n\ngord\n\nSent from my iPhone")
    box.add(d=d, from_name="Gord Mitchell", from_address=mc["personal_email"], subject="cheque coming",
            body=body, category="payment_promise", invoice_id=m["id"], promised=promised, story="6")
    used.add(m["id"])

    # 7. Ontario Craft remittance (HELD BACK: next-day check)
    o = w.by_tag["ocd_open"]
    oc = o["c"]
    ref = str(rng.randint(880000, 889999))
    subj, body, att = T.remit_ap_system(rng, {"c": oc, "invoices": [{**o, "amount_paid": o["amount"]}],
                                              "paid_date": today, "ref": ref})
    d = weekday_on_or_before(today - timedelta(days=st["ocd_remittance"]["days_ago"]))
    box.add(d=datetime.combine(d, time(17, 42), TZ), from_name="Ontario Craft Distributors AP", from_address=oc["ap_email"],
            subject=subj, body=body, attachments=att, category="remittance", invoice_id=o["id"], story="7", held=True)
    used.add(o["id"])


# ----------------------------------------------------------------------------- data-driven emails

def remittance_emails(box: Inbox, w: World, rng: random.Random, used: set[int]) -> None:
    lo, hi = box.start, S.TODAY - ONE
    groups: dict[tuple[int, date], list[Row]] = {}
    for inv in w.invoices:
        if inv["paid_date"] and lo <= inv["paid_date"] <= hi and inv["id"] not in used:
            groups.setdefault((inv["customer_id"], inv["paid_date"]), []).append(inv)
    keys = sorted(groups, key=lambda k: (0 if any(i.get("short_pay") for i in groups[k]) else 1, rng.random()))
    for key in keys[:S.TARGET_REMITTANCES]:
        invs = groups[key]
        c = invs[0]["c"]
        paid = key[1]
        recv = min(weekday_on_or_after(paid + timedelta(days=rng.choice([0, 0, 1, 2]))), hi)
        ref = str(rng.randint(10000, 99999)) if c["method"] == "cheque" else str(rng.randint(880000, 889999))
        if any(i.get("short_pay") for i in invs):
            kind = "short_pay"
        elif c["method"] == "vendor_portal":
            kind = "portal"
        elif c["method"] == "cheque":
            kind = "cheque"
        elif c["method"] == "credit_card":
            kind = "card"
        elif c["tone"] == "formal":
            kind = rng.choice(["ap_system", "letter"])
        else:
            kind = rng.choice(["casual_eft", "bank_notice", "ap_system" if c.get("ap") else "casual_eft"])
        person = w.payer(c)
        address = person[2]
        if c.get("personal_email") and rng.random() < 0.5:
            address = c["personal_email"]
        ctx = {"c": c, "invoices": invs, "paid_date": paid, "ref": ref, "tone": c["tone"],
               "to_name": "Linda", "short": invs[0].get("short_pay")}
        subj, body, att = T.REMIT_TEMPLATES[kind](rng, ctx)
        if kind in ("casual_eft", "cheque", "card", "letter", "short_pay"):
            body += "\n" + sig_for(rng, c, person)
        from_name = {"portal": "FreshMart Supplier Services", "bank_notice": "Lakeview Business Payments",
                     "ap_system": f"{c['name']} Accounts Payable"}.get(kind, person[0])
        from_addr = "payments-noreply@lakeviewpay.com" if kind == "bank_notice" else address
        box.add(d=recv, from_name=from_name, from_address=from_addr, subject=subj, body=body, attachments=att,
                category="remittance", invoice_id=invs[0]["id"])
        used.update(i["id"] for i in invs if not i.get("short_pay"))


def _promise_kind(rng: random.Random, c: dict[str, Any]) -> str:
    if c["tone"] == "formal":
        return rng.choice(["payment_run", "batch", "net_receipt", "cheque_run" if c["method"] == "cheque" else "payment_run"])
    if c["tone"] == "casual":
        return rng.choice(["eft_week", "end_next_week", "today", "split", "vague", "cheque_run" if c["method"] == "cheque" else "eft_week"])
    return rng.choice(["processing", "end_next_week", "vague", "payment_run"])


def _promised_for(kind: str, recv: date, target: date) -> date | None:
    if kind == "vague":
        return None
    if kind == "end_next_week":
        return friday_of_next_week(recv)
    if kind == "eft_week":
        return recv + timedelta(days=max(0, 4 - recv.weekday()))
    if kind == "today":
        return recv
    if kind == "processing":
        return weekday_on_or_after(recv + timedelta(days=3))
    return target


def promise_emails(box: Inbox, w: World, rng: random.Random, used: set[int], n_target: int) -> None:
    lo = box.start + timedelta(days=4)
    cands = []
    for inv in w.invoices:
        if inv["id"] in used or inv["status"] == "draft" or inv.get("short_pay"):
            continue
        if inv["paid_date"] and lo + timedelta(days=6) <= inv["paid_date"] <= S.TODAY - ONE \
                and (inv["paid_date"] - inv["due_date"]).days >= -2:
            cands.append((inv, inv["paid_date"]))
        elif not inv["paid_date"] and inv["due_date"] < S.TODAY - timedelta(days=2):
            cands.append((inv, weekday_on_or_after(S.TODAY + timedelta(days=rng.randint(3, 12)))))
    rng.shuffle(cands)
    made = 0
    for inv, target in cands:
        if made >= n_target:
            break
        c = inv["c"]
        kind = _promise_kind(rng, c)
        lead = rng.randint(7, 11) if kind == "end_next_week" else rng.randint(2, 8)
        recv = weekday_on_or_before(min(target - timedelta(days=lead), S.TODAY - ONE))
        if kind == "today":
            recv = weekday_on_or_before(min(target, S.TODAY - ONE))
        if recv < lo or recv < inv["due_date"] - timedelta(days=7) or recv <= inv["issued_date"]:
            continue
        promised = _promised_for(kind, recv, target)
        invs = [inv]
        if kind == "batch":
            invs += [i for i in w.invoices if i["customer_id"] == inv["customer_id"] and i["paid_date"] == inv["paid_date"]
                     and i["id"] != inv["id"] and i["paid_date"]][:2]
        person = w.payer(c)
        address = c["personal_email"] if c.get("personal_email") and rng.random() < 0.4 else person[2]
        parent = None
        if rng.random() < 0.45:                               # Linda chased first
            rd = weekday_on_or_before(recv - timedelta(days=rng.randint(1, 3)))
            if rd >= box.start and rd > inv["due_date"]:
                s_, b_, a_ = T.reminder_from_linda(rng, inv, c, (rd - inv["due_date"]).days)
                parent = box.add(d=rd, from_name=S.STAFF["linda"]["name"], from_address=S.STAFF["linda"]["email"],
                                 to=person[2], cc=S.INBOX, subject=s_, body=b_, attachments=a_,
                                 category="customer_other", invoice_id=inv["id"])
        ctx = {"c": c, "invoices": invs, "promised": promised or target, "tone": c["tone"], "to_name": "Linda"}
        subj, body, att = T.PROMISE_TEMPLATES[kind](rng, ctx)
        body += "\n" + sig_for(rng, c, person)
        if parent is not None:
            subj = f"RE: {parent['subject']}"
            body += T.quote(parent)
        box.add(d=recv, from_name=person[0], from_address=address, subject=subj, body=body, attachments=att,
                category="payment_promise", invoice_id=inv["id"], promised=promised, parent=parent)
        used.add(inv["id"])
        made += 1


def dispute_emails(box: Inbox, w: World, rng: random.Random, used: set[int], n_target: int) -> None:
    # Pawsome short-pay story (crushed skid) first
    sp = next((i for i in w.invoices if i.get("short_pay")), None)
    kinds = list(T.DISPUTE_TEMPLATES)
    made = 0
    if sp:
        recv = weekday_on_or_before(sp["paid_date"] - timedelta(days=rng.randint(6, 10)))
        if recv >= box.start:
            main = T.main_line(sp)
            ctx = {"c": sp["c"], "invoice": sp, "amount": sp["short_pay"], "qty": round(main["quantity"] / 6),
                   "tone": sp["c"]["tone"], "to_name": "Marta", "line": main}
            subj, body, att = T.dispute_crushed(rng, ctx)
            person = w.contact(sp["c"])
            box.add(d=recv, from_name=person[0], from_address=person[2], cc=S.STAFF["marta"]["email"], subject=subj,
                    body=body + "\n" + sig_for(rng, sp["c"], person), attachments=att, category="dispute",
                    invoice_id=sp["id"], disputed=sp["short_pay"])
            made += 1
    cands = [i for i in w.invoices if i["paid_date"] and i["id"] not in used and not i.get("short_pay")
             and box.start <= i["issued_date"] + timedelta(days=4) and i["paid_date"] >= i["issued_date"] + timedelta(days=10)]
    rng.shuffle(cands)
    for inv in cands:
        if made >= n_target - (1 if S.MODE == "story" else 0):   # story: Kindred dispute is the last one
            break
        kind = kinds[made % len(kinds)]
        main = T.main_line(inv)
        recv = weekday_on_or_after(inv["issued_date"] + timedelta(days=rng.randint(3, 7)))
        if recv >= S.TODAY or recv >= inv["paid_date"]:
            continue
        if kind == "price":
            amount, qty = round(main["line_total"] * 0.08 * (1 + S.HST_RATE), 2), main["quantity"]
        elif kind == "missing_skid":
            qty = round(main["quantity"] / 4)
            amount = round(qty * main["unit_price"] * (1 + S.HST_RATE), 2)
        else:
            qty = int(round(main["quantity"] * rng.uniform(0.05, 0.2), -1))
            amount = round(qty * main["unit_price"] * (1 + S.HST_RATE), 2)
        ctx = {"c": inv["c"], "invoice": inv, "amount": amount, "qty": qty, "tone": inv["c"]["tone"],
               "to_name": rng.choice(["Marta", None]), "line": main}
        subj, body, att = T.DISPUTE_TEMPLATES[kind](rng, ctx)
        person = w.contact(inv["c"])
        msg = box.add(d=recv, from_name=person[0], from_address=person[2], cc=S.STAFF["marta"]["email"], subject=subj,
                      body=body + "\n" + sig_for(rng, inv["c"], person), attachments=att, category="dispute",
                      invoice_id=inv["id"], disputed=amount)
        if rng.random() < 0.5:
            reply = (f"Hi {T.first(person[0])},\n\nThanks for flagging – we're looking into it with production and will "
                     f"come back to you with a resolution (credit note or replacement) this week.\n\n"
                     f"{T.staff_signature(rng, 'marta')}{T.quote(msg)}")
            box.add(d=recv + ONE, from_name=S.STAFF["marta"]["name"], from_address=S.STAFF["marta"]["email"],
                    to=person[2], cc=S.INBOX, subject=f"RE: {subj}", body=reply, category="customer_other",
                    invoice_id=inv["id"], parent=msg)
        used.add(inv["id"])
        made += 1


def supplier_invoice_emails(box: Inbox, w: World, rng: random.Random) -> None:
    """Supplier invoice / e-bill emails for real bills received in the window."""
    for b in w.bills:
        if not b["supplier_id"] or not (box.start <= b["bill_date"] <= S.TODAY - ONE):
            continue
        s = w.sup_by_id[b["supplier_id"]]
        cfg = w.sup_cfg[s["key"]]
        if s["category"] in ("software", "insurance") or rng.random() < 0.15:
            continue
        kind = "ebill" if s["category"] == "utilities" else "invoice"
        subj, body, att = T.SUPPLIER_TEMPLATES[kind](rng, {"s": cfg, "bill": b})
        box.add(d=weekday_on_or_after(b["bill_date"]), from_name=f"{s['name']} Billing", from_address=cfg["email"],
                subject=subj, body=body, attachments=att, category="supplier", kind="auto" if kind == "ebill" else "business")


# ----------------------------------------------------------------------------- fillers

def filler_customer(box: Inbox, w: World, rng: random.Random, d: date) -> None:
    weights = {"hopfield": 3, "grandriver": 2, "littleoak": 2, "pawsome": 2, "lakeshore": 2, "mapleleaf": 1,
               "kindred": 3, "freshmart": 2, "valley": 1, "ocd": 2, "riverside": 1, "huron": 2, "northernharvest": 1}
    with_invoices = {id(i["c"]) for i in w.invoices}
    cfgs = [x for x in w.cfg_by_id.values() if id(x) in with_invoices]   # healthy mode: Northern Harvest has none
    c = rng.choices(cfgs, weights=[weights[x["key"]] for x in cfgs])[0]
    recent = [i for i in w.invoices if i["c"] is c and i["issued_date"] <= d and i["status"] != "draft"]
    inv = recent[-1] if recent else next(i for i in w.invoices if i["c"] is c)
    kinds = ["new_po", "reorder", "artwork", "proof_ok", "lead_time", "resend_invoice", "billing_address",
             "samples", "statement"]
    if c["tone"] == "formal":
        kinds += ["delivery_appt", "coi", "statement", "resend_invoice"]
    if c.get("vendor_number"):
        kinds += ["vendor_portal"]
    kind = rng.choice(kinds)
    if kind in ("reorder", "proof_ok") and c["tone"] == "formal":
        kind = "new_po"
    n = rng.randint(1, 999)
    po_new = c["po"].format(n=c["po_start"] + 400 + n, yy=f"{d.year % 100:02d}")
    ctx = {"c": c, "invoice": inv, "tone": c["tone"], "to_name": rng.choice(["Marta", None]), "po_new": po_new,
           "qty": rng.choice([2000, 2500, 3000, 5000, 7500, 10000, 12000, 15000, 20000]),
           "ship": weekday_on_or_after(d + timedelta(days=rng.randint(12, 28)))}
    subj, body, att = T.CUSTOMER_OTHER_TEMPLATES[kind](rng, ctx)
    person = w.payer(c) if kind in ("resend_invoice", "billing_address", "statement", "vendor_portal") else w.contact(c)
    address = c["personal_email"] if c.get("personal_email") and rng.random() < 0.25 else person[2]
    cc = S.STAFF["marta"]["email"] if kind in ("new_po", "reorder", "artwork") and rng.random() < 0.6 else \
        (S.STAFF["daniel"]["email"] if rng.random() < 0.08 else None)
    msg = box.add(d=d, from_name=person[0], from_address=address, cc=cc, subject=subj,
                  body=body + "\n" + sig_for(rng, c, person), attachments=att, category="customer_other",
                  invoice_id=inv["id"] if kind in ("resend_invoice",) else None)
    if rng.random() < 0.2 and d < S.TODAY - ONE:
        staff = {"resend_invoice": "linda", "statement": "linda", "billing_address": "linda",
                 "delivery_appt": "shipping"}.get(kind, "marta")
        s2, b2, a2 = T.staff_reply(rng, staff, msg, kind)
        box.add(d=d, from_name=S.STAFF[staff]["name"], from_address=S.STAFF[staff]["email"], to=address, cc=S.INBOX,
                subject=s2, body=b2, attachments=a2, category="customer_other",
                invoice_id=msg["gt_invoice_id"], parent=msg)


def filler_supplier(box: Inbox, w: World, rng: random.Random, d: date, done: set[str]) -> None:
    kinds = ["statement", "delivery", "bol", "ink_order", "thanks", "die_proof", "maintenance", "overdue",
             "price_increase", "holiday", "delivery", "bol"]
    kind = rng.choice(kinds)
    if kind in ("price_increase", "holiday") and kind in done:
        kind = "delivery"
    key = {"delivery": rng.choice(["greatlakes", "atlantic"]), "bol": "swofreight", "ink_order": "primeflex",
           "die_proof": "precision", "maintenance": "corrugator", "price_increase": rng.choice(["greatlakes", "atlantic"]),
           "holiday": rng.choice(["greatlakes", "atlantic", "primeflex"])}.get(
        kind, rng.choice(["greatlakes", "atlantic", "primeflex", "bondtech", "swofreight", "pallets"]))
    cfg = w.sup_cfg[key]
    sid = next(s["id"] for s in w.sup_by_id.values() if s["key"] == key)
    sbills = [b for b in w.bills if b["supplier_id"] == sid]
    paid_recent = [b for b in sbills if b["paid_date"] and box.start <= b["paid_date"] <= d]
    open_b = [b for b in sbills if not b["paid_date"] or b["paid_date"] > d]
    open_b = [b for b in open_b if b["bill_date"] <= d]
    ctx: dict[str, Any] = {"s": cfg, "when": weekday_on_or_after(d + timedelta(days=rng.randint(1, 5))),
                           "effective": date(d.year + (d.month == 12), d.month % 12 + 1, 1),
                           "consignee": rng.choice([c["name"] for c in S.CUSTOMERS]), "open_bills": open_b}
    if kind == "thanks":
        if not paid_recent:
            kind = "delivery"
        else:
            ctx["bill"] = rng.choice(paid_recent)
    if kind == "overdue":
        near = [b for b in open_b if b["due_date"] <= d + timedelta(days=5)]
        if not near:
            kind = "statement"
        else:
            ctx["bill"] = rng.choice(near)
    subj, body, att = T.SUPPLIER_TEMPLATES[kind](rng, ctx)
    to = S.STAFF["raj"]["email"] if kind in ("delivery", "die_proof", "maintenance") else S.INBOX
    cc = S.INBOX if to != S.INBOX else None
    sender = cfg["rep_email"] if kind in ("delivery", "die_proof", "maintenance", "price_increase") else cfg["email"]
    box.add(d=d, from_name=cfg["contact"] if sender == cfg["rep_email"] else f"{cfg['name']}", from_address=sender,
            to=to, cc=cc, subject=subj, body=body, attachments=att, category="supplier")
    done.add(kind)


def filler_noise(box: Inbox, rng: random.Random, fk: Faker, d: date) -> None:
    tpl = rng.choice(T.NOISE_TEMPLATES)
    name, addr, subj, body, att, labels = tpl(rng, fk)
    internal = "northboundbox" in addr
    box.add(d=d, from_name=name, from_address=addr, subject=subj, body=body, attachments=att, labels=labels,
            category="noise", kind="business" if internal else rng.choice(["auto", "any", "business"]))


def fill_days(box: Inbox, w: World, rng: random.Random, fk: Faker) -> None:
    days = [box.start + timedelta(days=k) for k in range(S.EMAIL_HISTORY_DAYS)]
    targets = {d: rng.randint(*(S.EMAILS_PER_WEEKDAY if d.weekday() < 5 else S.EMAILS_PER_WEEKEND_DAY)) for d in days}
    total = sum(targets.values())
    placed = box.day_counts()
    have = {c: sum(1 for e in box.items if e["gt_category"] == c) for c in S.EMAIL_MIX}
    need = {c: max(0, round(share * total) - have[c]) for c, share in S.EMAIL_MIX.items()}
    slots_weekday = [d for d in days if d.weekday() < 5 for _ in range(max(0, targets[d] - placed.get(d, 0)))]
    slots_weekend = [d for d in days if d.weekday() >= 5 for _ in range(max(0, targets[d] - placed.get(d, 0)))]
    pool = ["customer_other"] * need["customer_other"] + ["supplier"] * need["supplier"]
    pool += ["noise"] * max(0, len(slots_weekday) - len(pool))
    rng.shuffle(pool)
    done: set[str] = set()
    for d, cat in zip(slots_weekday, pool):
        if cat == "customer_other":
            filler_customer(box, w, rng, d)
        elif cat == "supplier":
            filler_supplier(box, w, rng, d, done)
        else:
            filler_noise(box, rng, fk, d)
    for d in slots_weekend:
        filler_noise(box, rng, fk, d)


# ----------------------------------------------------------------------------- entry point

def generate_emails(data: dict[str, Any]) -> list[Row]:
    """Build the inbox from the accounting dataset. Returns rows ready for the `emails` table."""
    rng = random.Random(S.SEED + 7)
    fk = Faker("en_CA")
    fk.seed_instance(S.SEED)
    w = World(data)
    box = Inbox(rng)
    used: set[int] = set()
    if S.MODE == "story":
        story_emails(box, w, rng, used)
    story_used = set(used)
    n_story_promises = sum(1 for e in box.items if e["gt_category"] == "payment_promise")
    promise_emails(box, w, rng, set(story_used), S.TARGET_PROMISES - n_story_promises)
    dispute_emails(box, w, rng, used, S.TARGET_DISPUTES)
    remittance_emails(box, w, rng, set(story_used))
    supplier_invoice_emails(box, w, rng)
    fill_days(box, w, rng, fk)
    rows = box.finalise()
    _check(rows, data)
    return rows


def _check(rows: list[Row], data: dict[str, Any]) -> None:
    """Fail loudly if an email references an invoice that doesn't exist or a story email is missing."""
    ids = {i["id"] for i in data["invoices"]}
    bad = [r["message_id"] for r in rows if r["gt_invoice_id"] and r["gt_invoice_id"] not in ids]
    if bad:
        raise RuntimeError(f"Emails reference unknown invoices: {bad[:5]}")
    if S.MODE != "story":
        return
    stories = {r["gt_story"] for r in rows if r["gt_story"]}
    missing = {"1", "1a", "2", "3", "4", "5", "6", "7"} - stories
    if missing:
        raise RuntimeError(f"Story emails missing: {sorted(missing)}")
