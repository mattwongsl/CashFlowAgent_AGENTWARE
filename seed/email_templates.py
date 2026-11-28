"""Email templates for the seeded Northbound inbox (pure Python, no LLM).

Each template is a function (rng, ctx) -> (subject, body, attachment_names). Templates only
format text; generate_emails.py decides who sends what, when, about which invoice.
"""
from __future__ import annotations

import random
from datetime import date, datetime
from typing import Any, Callable

from seed import scenario as S

Ctx = dict[str, Any]
Result = tuple[str, str, list[str]]

# ----------------------------------------------------------------------------- formatting helpers


def money(x: float) -> str:
    return f"${x:,.2f}"


def d_long(d: date) -> str:
    return f"{d:%A}, {d:%B} {d.day}"


def d_short(d: date) -> str:
    return f"{d:%b} {d.day}"


def d_num(d: date) -> str:
    return d.strftime("%Y-%m-%d")


def first(name: str) -> str:
    return name.split()[0]


DISCLAIMERS = [
    "CONFIDENTIALITY NOTICE: This e-mail message, including any attachments, is for the sole use of the "
    "intended recipient(s) and may contain confidential and privileged information. Any unauthorized review, "
    "use, disclosure or distribution is prohibited. If you are not the intended recipient, please contact the "
    "sender by reply e-mail and destroy all copies of the original message.",
    "This message and any attachments are intended only for the addressee and may contain information that is "
    "privileged and confidential. If you have received this message in error, please notify the sender "
    "immediately and delete it.",
]
ENV_LINE = "Please consider the environment before printing this email."


def signature(rng: random.Random, name: str, title: str | None, company: str, phone: str | None = None,
              address: str | None = None, email: str | None = None, formal: bool = False) -> str:
    """A realistic signature block; formal ones get addresses and disclaimers."""
    if not formal and rng.random() < 0.25:
        return f"{first(name)}\n\nSent from my iPhone"
    lines = [name]
    if title:
        lines.append(title if rng.random() < 0.5 else f"{title} | {company}")
    if not title or "|" not in lines[-1]:
        lines.append(company)
    if phone:
        lines.append(rng.choice([f"T: {phone}", f"Tel. {phone}", phone, f"Office: {phone}"]))
    if email and rng.random() < 0.4:
        lines.append(email)
    if address and (formal or rng.random() < 0.3):
        lines.append(address)
    block = "\n".join(lines)
    if formal:
        if rng.random() < 0.5:
            block += "\n\n" + ENV_LINE
        block += "\n\n" + rng.choice(DISCLAIMERS)
    elif rng.random() < 0.15:
        block += "\n\n" + ENV_LINE
    return block


def staff_signature(rng: random.Random, key: str) -> str:
    st = S.STAFF[key]
    return (f"{st['name']}\n{st['title']}\n{S.BUSINESS['name']}\n{S.BUSINESS['phone']} ext. {st['ext']}\n"
            f"{S.BUSINESS['address']}")


def greet(rng: random.Random, name: str | None, tone: str) -> str:
    if tone == "formal":
        opts = ["Good morning,", "Hello,", "Good afternoon,", f"Dear {name}," if name else "Dear Accounts Receivable,",
                "To whom it may concern,", f"Hello {name}," if name else "Hello,"]
    elif tone == "casual":
        opts = [f"Hi {name}!" if name else "Hi there!", f"Hey {name}," if name else "Hey,", "Hi all,",
                f"Morning {name}," if name else "Morning!", "hi,", "Hello!"]
    else:
        opts = [f"Hi {name}," if name else "Hi,", "Hello,", f"Good morning {name}," if name else "Good morning,"]
    return rng.choice(opts)


def signoff(rng: random.Random, tone: str) -> str:
    return rng.choice({"formal": ["Regards,", "Kind regards,", "Best regards,", "Thank you,", "Sincerely,"],
                       "casual": ["Cheers,", "Thanks!", "Thanks so much,", "Talk soon,", "thx", "Cheers!"],
                       "neutral": ["Thanks,", "Best,", "Regards,", "Thank you,", "Many thanks,"]}[tone])


def typo(rng: random.Random, text: str, p: float = 0.3) -> str:
    """Occasionally introduce a realistic typo."""
    if rng.random() > p:
        return text
    swaps = [("the ", "teh "), ("receive", "recieve"), ("payment", "paymnet"), ("thanks", "thnaks"),
             ("invoice", "invocie"), ("week", "wek"), ("you ", "yuo "), ("just", "jsut")]
    rng.shuffle(swaps)
    for a, b in swaps:
        if a in text:
            return text.replace(a, b, 1)
    return text


def quote(prev: dict[str, Any]) -> str:
    """Quoted previous message, Gmail style."""
    ts: datetime = prev["received_at"]
    hdr = (f"On {ts:%a}, {ts:%b} {ts.day}, {ts.year} at {ts:%-I:%M %p} {prev['from_name']} "
           f"<{prev['from_address']}> wrote:")
    body = "\n".join("> " + ln if ln else ">" for ln in prev["body_text"].splitlines())
    return f"\n\n{hdr}\n{body}"


def lines_summary(inv: dict[str, Any]) -> str:
    main = max(inv["lines"], key=lambda l: l["line_total"])
    return main["description"].split(" — ")[0]


def main_line(inv: dict[str, Any]) -> dict[str, Any]:
    return max(inv["lines"], key=lambda l: l["line_total"])


def pdf(prefix: str, ref: str) -> str:
    return f"{prefix}_{ref}.pdf".replace(" ", "_").replace("#", "")


# ----------------------------------------------------------------------------- payment promises
# ctx: c (customer cfg), sender (name,title), invoices (list), promised (date|None), tone

def _inv_list(invs: list[dict[str, Any]]) -> str:
    return ", ".join(i["invoice_number"] for i in invs)


def promise_payment_run(rng: random.Random, ctx: Ctx) -> Result:
    inv, p, c = ctx["invoices"][0], ctx["promised"], ctx["c"]
    body = (f"{greet(rng, None, 'formal')}\n\nThis is to confirm that invoice {inv['invoice_number']} "
            f"(PO {inv['po_number']}) in the amount of {money(inv['amount'])} has been approved and is scheduled "
            f"in our next payment run on {d_long(p)}.\n\nPayment will be issued by {'EFT' if c['method'] != 'cheque' else 'cheque'} "
            f"to the banking details on file.\n\n{signoff(rng, 'formal')}\n")
    return f"RE: Invoice {inv['invoice_number']} – payment status", body, []


def promise_cheque_run(rng: random.Random, ctx: Ctx) -> Result:
    inv, p = ctx["invoices"][0], ctx["promised"]
    body = (f"{greet(rng, ctx.get('to_name'), ctx['tone'])}\n\nWe'll release payment for {inv['invoice_number']} once the cheque "
            f"run goes out {'Friday' if p.weekday() == 4 else d_long(p)}. It usually takes a couple of days to reach you "
            f"by mail after that.\n\n{signoff(rng, ctx['tone'])}\n")
    return f"RE: {inv['invoice_number']} past due", body, []


def promise_net_from_receipt(rng: random.Random, ctx: Ctx) -> Result:
    inv, p = ctx["invoices"][0], ctx["promised"]
    body = (f"{greet(rng, None, 'formal')}\n\nThank you for your email. Please note that our Accounts Payable department "
            f"processes vendor invoices on Net {ctx['c']['terms']} terms from the date the invoice is received and "
            f"matched to a goods receipt, not from the invoice date.\n\nInvoice {inv['invoice_number']} was received "
            f"and matched on our side later than the invoice date, so you can expect payment around {d_short(p)}.\n\n"
            f"{signoff(rng, 'formal')}\n")
    return f"Re: Statement of account – {S.BUSINESS['short']}", body, []


def promise_eft_this_week(rng: random.Random, ctx: Ctx) -> Result:
    inv = ctx["invoices"][0]
    body = typo(rng, f"{greet(rng, ctx.get('to_name'), 'casual')}\n\nSorry for the delay on {inv['invoice_number']}! "
                     f"Things have been crazy here. I'll send the EFT this week, by {d_short(ctx['promised'])} at the "
                     f"latest.\n\n{signoff(rng, 'casual')}\n")
    return f"Re: {inv['invoice_number']}", body, []


def promise_end_next_week(rng: random.Random, ctx: Ctx) -> Result:
    inv = ctx["invoices"][0]
    body = (f"{greet(rng, ctx.get('to_name'), ctx['tone'])}\n\nThanks for the nudge on {inv['invoice_number']} "
            f"({money(inv['amount'])}). We're just waiting on a large customer payment to land, so we'll have this paid "
            f"by end of next week.\n\nAppreciate your patience.\n\n{signoff(rng, ctx['tone'])}\n")
    return f"RE: Overdue invoice {inv['invoice_number']}", body, []


def promise_batch(rng: random.Random, ctx: Ctx) -> Result:
    invs, p = ctx["invoices"], ctx["promised"]
    total = sum(i["amount"] for i in invs)
    body = (f"{greet(rng, None, 'formal')}\n\nPlease be advised the following invoices have been approved for payment "
            f"and are included in our batch scheduled for {d_num(p)}:\n\n"
            + "\n".join(f"  {i['invoice_number']}   PO {i['po_number']}   {money(i['amount'])}" for i in invs)
            + f"\n\n  Total: {money(total)}\n\nVendor # {ctx['c'].get('vendor_number') or 'n/a'}\n\n{signoff(rng, 'formal')}\n")
    return f"Payment approval – Vendor {ctx['c'].get('vendor_number') or S.BUSINESS['short']}", body, []


def promise_processing(rng: random.Random, ctx: Ctx) -> Result:
    inv = ctx["invoices"][0]
    body = (f"{greet(rng, ctx.get('to_name'), 'neutral')}\n\nI've processed payment for {inv['invoice_number']} today. "
            f"Our bank says 2–3 business days, so it should be in your account by {d_short(ctx['promised'])}.\n\n"
            f"{signoff(rng, 'neutral')}\n")
    return f"RE: Payment for {inv['invoice_number']}", body, []


def promise_vague(rng: random.Random, ctx: Ctx) -> Result:
    inv = ctx["invoices"][0]
    body = rng.choice([
        f"{greet(rng, ctx.get('to_name'), ctx['tone'])}\n\nThanks for the reminder. I've passed {inv['invoice_number']} "
        f"along to our controller for approval, it should be sorted shortly.\n\n{signoff(rng, ctx['tone'])}\n",
        f"{greet(rng, ctx.get('to_name'), ctx['tone'])}\n\nWe're aware of {inv['invoice_number']}. It's in the queue "
        f"and we'll get it paid as soon as we can.\n\n{signoff(rng, ctx['tone'])}\n",
        f"hi, yes we have this one. will get to it asap, just juggling a few things this month\n\n{signoff(rng, 'casual')}\n",
    ])
    return f"RE: {inv['invoice_number']} – reminder", body, []


def promise_split(rng: random.Random, ctx: Ctx) -> Result:
    inv, p = ctx["invoices"][0], ctx["promised"]
    half = round(inv["amount"] / 2, 2)
    body = (f"{greet(rng, ctx.get('to_name'), ctx['tone'])}\n\nWould it be OK if we split {inv['invoice_number']}? "
            f"We can send {money(half)} on {d_short(p)} and the balance two weeks after. Cash is a bit tight after our "
            f"slow season.\n\n{signoff(rng, ctx['tone'])}\n")
    return f"{inv['invoice_number']} – payment plan?", body, []


def promise_today(rng: random.Random, ctx: Ctx) -> Result:
    inv = ctx["invoices"][0]
    body = rng.choice([
        f"oops, sorry - paying {inv['invoice_number']} today!\n\n{signoff(rng, 'casual')}\n",
        f"{greet(rng, ctx.get('to_name'), 'casual')}\n\nMy bad, that one slipped through the cracks. Sending payment for "
        f"{inv['invoice_number']} this afternoon.\n\n{signoff(rng, 'casual')}\n",
    ])
    return f"Re: {inv['invoice_number']}", body, []


PROMISE_TEMPLATES: dict[str, Callable[[random.Random, Ctx], Result]] = {
    "payment_run": promise_payment_run, "cheque_run": promise_cheque_run, "net_receipt": promise_net_from_receipt,
    "eft_week": promise_eft_this_week, "end_next_week": promise_end_next_week, "batch": promise_batch,
    "processing": promise_processing, "vague": promise_vague, "split": promise_split, "today": promise_today,
}

# ----------------------------------------------------------------------------- remittances
# ctx: c, invoices, paid_date, ref, tone


def _remit_table(invs: list[dict[str, Any]]) -> str:
    rows = [f"  {'Invoice #':<12}{'Inv. Date':<13}{'PO #':<16}{'Amount':>14}"]
    rows += [f"  {i['invoice_number']:<12}{d_num(i['issued_date']):<13}{i['po_number']:<16}{money(i['amount_paid']):>14}"
             for i in invs]
    return "\n".join(rows)


def remit_ap_system(rng: random.Random, ctx: Ctx) -> Result:
    invs, ref, total = ctx["invoices"], ctx["ref"], sum(i["amount_paid"] for i in ctx["invoices"])
    body = (f"REMITTANCE ADVICE\n\nPayer: {ctx['c']['name']}\nPayee: {S.BUSINESS['name']}\n"
            f"Vendor No.: {ctx['c'].get('vendor_number') or '—'}\nPayment No.: {ref}\nPayment Date: {d_num(ctx['paid_date'])}\n"
            f"Payment Method: Electronic Funds Transfer\n\n{_remit_table(invs)}\n\n  {'TOTAL':<41}{money(total):>14}\n\n"
            f"This is an automated message from our accounts payable system. Please do not reply.\n"
            f"For inquiries contact {ctx['c'].get('ap_email') or ctx['c']['email']}.\n")
    subj = f"Remittance Advice – Payment #{ref} – {money(total)} – Invoices {_inv_list(invs)}"
    return subj, body, [f"Remittance_Advice_{ref}.pdf"]


def remit_portal(rng: random.Random, ctx: Ctx) -> Result:
    invs, ref, total = ctx["invoices"], ctx["ref"], sum(i["amount_paid"] for i in ctx["invoices"])
    body = (f"Supplier Payment Notification\n\nDear Supplier,\n\nA payment has been released to your account through "
            f"the {ctx['c']['name']} Supplier Portal.\n\nVendor Number: {ctx['c'].get('vendor_number')}\n"
            f"Payment Reference: {ref}\nValue Date: {d_num(ctx['paid_date'])}\nAmount: {money(total)} CAD\n\n"
            f"{_remit_table(invs)}\n\nLog in to the Supplier Portal to view or download the full remittance.\n\n"
            f"FreshMart Supplier Services\n\n{DISCLAIMERS[0]}\n")
    return f"Payment Notification – Vendor {ctx['c'].get('vendor_number')} – {money(total)}", body, [f"PMT_{ref}.pdf"]


def remit_cheque_mailed(rng: random.Random, ctx: Ctx) -> Result:
    invs, ref = ctx["invoices"], ctx["ref"]
    total = sum(i["amount_paid"] for i in invs)
    body = (f"{greet(rng, ctx.get('to_name'), ctx['tone'])}\n\nCheque #{ref} for {money(total)} was mailed today "
            f"covering {_inv_list(invs)}. Remittance stub attached.\n\n{signoff(rng, ctx['tone'])}\n")
    return f"Cheque #{ref} – {_inv_list(invs)}", body, [f"Cheque_Stub_{ref}.pdf"]


def remit_casual_eft(rng: random.Random, ctx: Ctx) -> Result:
    inv = ctx["invoices"][0]
    body = typo(rng, rng.choice([
        f"{greet(rng, ctx.get('to_name'), 'casual')}\n\nJust sent the EFT for {inv['invoice_number']} "
        f"({money(inv['amount_paid'])}). Should show up in a day or so.\n\n{signoff(rng, 'casual')}\n",
        f"paid {inv['invoice_number']} this morning - {money(inv['amount_paid'])}. thanks for the quick turnaround on that order!\n",
        f"{greet(rng, ctx.get('to_name'), 'casual')}\n\nPayment's gone out for invoice {inv['invoice_number']}. "
        f"Confirmation # {ctx['ref']}.\n\n{signoff(rng, 'casual')}\n",
    ]))
    return rng.choice([f"Paid {inv['invoice_number']}", f"Re: {inv['invoice_number']}", "payment sent"]), body, []


def remit_bank_notice(rng: random.Random, ctx: Ctx) -> Result:
    invs, total = ctx["invoices"], sum(i["amount_paid"] for i in ctx["invoices"])
    body = (f"Payment Notification\n\n{ctx['c']['name'].upper()} has sent you a payment.\n\nAmount: {money(total)} CAD\n"
            f"Expected deposit date: {d_num(ctx['paid_date'])}\nReference: {ctx['ref']}\n"
            f"Remittance information: {', '.join('INV ' + i['invoice_number'] for i in invs)}\n\n"
            f"This notification was sent on behalf of {ctx['c']['name']} by Lakeview Business Payments. "
            f"Do not reply to this message.\n")
    return f"You've received a payment from {ctx['c']['name']}", body, []


def remit_formal_letter(rng: random.Random, ctx: Ctx) -> Result:
    invs, total = ctx["invoices"], sum(i["amount_paid"] for i in ctx["invoices"])
    body = (f"{greet(rng, None, 'formal')}\n\nPlease find attached remittance advice for payment of {money(total)} "
            f"issued on {d_long(ctx['paid_date'])}, applied as follows:\n\n{_remit_table(invs)}\n\n"
            f"Kindly apply accordingly and contact us with any discrepancies.\n\n{signoff(rng, 'formal')}\n")
    return f"Remittance – {ctx['c']['name']} – {d_num(ctx['paid_date'])}", body, [f"Remittance_{ref_clean(ctx['ref'])}.pdf"]


def remit_card(rng: random.Random, ctx: Ctx) -> Result:
    inv = ctx["invoices"][0]
    body = (f"{greet(rng, ctx.get('to_name'), 'casual')}\n\nI put {inv['invoice_number']} on the company card through "
            f"your payment link just now ({money(inv['amount_paid'])}). Let me know if it didn't go through!\n\n"
            f"{signoff(rng, 'casual')}\n")
    return f"Paid {inv['invoice_number']} by card", body, []


def remit_short_pay(rng: random.Random, ctx: Ctx) -> Result:
    inv, short = ctx["invoices"][0], ctx["short"]
    body = (f"{greet(rng, ctx.get('to_name'), 'neutral')}\n\nWe've paid {inv['invoice_number']} today, short "
            f"{money(short)} for the crushed skid we discussed (PO {inv['po_number']}). Payment amount: "
            f"{money(inv['amount_paid'])}. Please issue a credit note for the difference.\n\n{signoff(rng, 'neutral')}\n")
    return f"Remittance – {inv['invoice_number']} (short paid)", body, [f"Remittance_{ref_clean(ctx['ref'])}.pdf"]


def ref_clean(ref: str) -> str:
    return "".join(ch for ch in str(ref) if ch.isalnum())


REMIT_TEMPLATES = {"ap_system": remit_ap_system, "portal": remit_portal, "cheque": remit_cheque_mailed,
                   "casual_eft": remit_casual_eft, "bank_notice": remit_bank_notice, "letter": remit_formal_letter,
                   "card": remit_card, "short_pay": remit_short_pay}

# ----------------------------------------------------------------------------- disputes
# ctx: c, invoice, amount (CAD incl. HST in dispute), qty, tone, line


def _dispute(rng: random.Random, ctx: Ctx, subject: str, problem: str, ask: str, attach: list[str]) -> Result:
    inv = ctx["invoice"]
    body = (f"{greet(rng, ctx.get('to_name'), ctx['tone'])}\n\n{problem}\n\n{ask}\n\nInvoice: {inv['invoice_number']}\n"
            f"PO: {inv['po_number']}\nAmount in dispute: {money(ctx['amount'])}\n\n{signoff(rng, ctx['tone'])}\n")
    return subject.format(inv=inv["invoice_number"], po=inv["po_number"]), body, attach


def dispute_colour(rng: random.Random, ctx: Ctx) -> Result:
    return _dispute(rng, ctx, "Colour issue on PO {po} – {inv}",
                    f"The PMS 186 red on the last run came out pinkish – nowhere near our approved proof. About "
                    f"{ctx['qty']:,} units are unusable for retail.",
                    "We'd like a reprint or a credit for those units before we pay this invoice.",
                    [f"IMG_{rng.randint(4000, 9999)}.jpg", f"IMG_{rng.randint(4000, 9999)}.jpg"])


def dispute_dimensions(rng: random.Random, ctx: Ctx) -> Result:
    return _dispute(rng, ctx, "Wrong dimensions – {inv}",
                    f"The boxes on PO {ctx['invoice']['po_number']} measure about 3/16\" short on the inside length versus the "
                    f"die line we approved, so our product won't fit. {ctx['qty']:,} boxes affected.",
                    "Please advise on a re-run. We're holding payment on the affected quantity.",
                    ["measurements.pdf"])


def dispute_crushed(rng: random.Random, ctx: Ctx) -> Result:
    return _dispute(rng, ctx, "Damaged delivery – {inv}",
                    f"One skid arrived crushed (corner collapsed, bundles soaked). Driver noted it on the BOL. That's "
                    f"roughly {ctx['qty']:,} boxes we can't use.",
                    "Can you credit the damaged skid? Photos and signed POD attached.",
                    ["POD_signed.pdf", f"skid_damage_{rng.randint(1, 9)}.jpg"])


def dispute_short_ship(rng: random.Random, ctx: Ctx) -> Result:
    return _dispute(rng, ctx, "Short shipment on PO {po}",
                    f"We counted {ctx['qty']:,} fewer units than invoiced on {ctx['invoice']['invoice_number']}. "
                    f"That's well beyond the usual 10% under-run tolerance.",
                    "Please adjust the invoice to the quantity actually received or ship the balance.",
                    ["receiving_count.xlsx"])


def dispute_artwork(rng: random.Random, ctx: Ctx) -> Result:
    return _dispute(rng, ctx, "Wrong artwork printed – {inv}",
                    f"We approved proof v3 but the cartons were printed with the previous file (old ingredient list). "
                    f"{ctx['qty']:,} units can't go to market.",
                    "Please issue a credit note for those units; we'll need a reprint with the approved file.",
                    ["proof_v3_approved.pdf", "received_sample.jpg"])


def dispute_missing_skid(rng: random.Random, ctx: Ctx) -> Result:
    return _dispute(rng, ctx, "Missing skid – PO {po}",
                    "We never received skid 3 of 4 on this delivery. Packing slip says 4, our receiver signed for 3.",
                    "Please check with your carrier and hold the invoice for that skid until it's found.",
                    ["packing_slip.pdf"])


def dispute_price(rng: random.Random, ctx: Ctx) -> Result:
    line = ctx["line"]
    return _dispute(rng, ctx, "Price discrepancy {inv}",
                    f"The unit price on {ctx['invoice']['invoice_number']} is ${line['unit_price']:.4f} but our quote "
                    f"was ${line['unit_price'] * 0.92:.4f}. Difference on {line['quantity']:,} units.",
                    "Please send a corrected invoice or credit note for the difference.",
                    ["quote_reference.pdf"])


def dispute_glue(rng: random.Random, ctx: Ctx) -> Result:
    return _dispute(rng, ctx, "Boxes splitting at manufacturer's joint – {inv}",
                    f"Our line is rejecting a lot of boxes from this lot – the glue flap is popping open when erected. "
                    f"Approx {ctx['qty']:,} pieces so far.",
                    "Can someone come look? We'd like a credit for the defective units.",
                    ["video_line_jam.mov"])


DISPUTE_TEMPLATES = {"colour": dispute_colour, "dimensions": dispute_dimensions, "crushed": dispute_crushed,
                     "short_ship": dispute_short_ship, "artwork": dispute_artwork, "missing_skid": dispute_missing_skid,
                     "price": dispute_price, "glue": dispute_glue}

# ----------------------------------------------------------------------------- customer_other
# ctx: c, invoice (recent), tone, to_name, po_new (str), qty


def cust_new_po(rng: random.Random, ctx: Ctx) -> Result:
    c, inv = ctx["c"], ctx["invoice"]
    body = (f"{greet(rng, ctx.get('to_name'), ctx['tone'])}\n\nPlease find attached PO {ctx['po_new']} for "
            f"{ctx['qty']:,} x {lines_summary(inv)}. Same artwork as last run, requested ship date "
            f"{d_short(ctx['ship'])}.\n\nPlease confirm receipt and lead time.\n\n{signoff(rng, ctx['tone'])}\n")
    return f"PO {ctx['po_new']} – {c['name']}", body, [f"PO_{ctx['po_new']}.pdf"]


def cust_reorder(rng: random.Random, ctx: Ctx) -> Result:
    inv = ctx["invoice"]
    body = typo(rng, f"{greet(rng, ctx.get('to_name'), 'casual')}\n\nCan we get a reorder of the same "
                     f"{lines_summary(inv).lower()} as PO {inv['po_number']}? Thinking {ctx['qty']:,} this time. "
                     f"Any chance of shipping in under 2 weeks?\n\n{signoff(rng, 'casual')}\n")
    return "Reorder?", body, []


def cust_artwork(rng: random.Random, ctx: Ctx) -> Result:
    body = (f"{greet(rng, ctx.get('to_name'), ctx['tone'])}\n\nAttached are the final artwork files for the new SKU. "
            f"We've outlined all fonts and the die line is on its own layer. Let us know if the bleed works with your "
            f"flexo setup.\n\n{signoff(rng, ctx['tone'])}\n")
    return "Artwork files – new carton", body, ["Carton_Artwork_FINAL.ai", "Dieline_v2.pdf"]


def cust_proof_ok(rng: random.Random, ctx: Ctx) -> Result:
    body = rng.choice([f"proof looks good, approved. go ahead!\n\n{signoff(rng, 'casual')}\n",
                       f"{greet(rng, ctx.get('to_name'), ctx['tone'])}\n\nArtwork proof v2 is approved as is. Please "
                       f"proceed to production.\n\n{signoff(rng, ctx['tone'])}\n"])
    return f"RE: Artwork proof – PO {ctx['po_new']}", body, []


def cust_lead_time(rng: random.Random, ctx: Ctx) -> Result:
    body = (f"{greet(rng, ctx.get('to_name'), ctx['tone'])}\n\nWhat's your current lead time on "
            f"{rng.choice(['44ECT C-flute RSCs', 'E-flute mailers', 'printed 4-colour display trays', 'die-cut inserts'])}? "
            f"We have a launch coming and need to plan around your MOQ.\n\n{signoff(rng, ctx['tone'])}\n")
    return "Lead time question", body, []


def cust_delivery_appt(rng: random.Random, ctx: Ctx) -> Result:
    body = (f"{greet(rng, None, 'formal')}\n\nPlease book a delivery appointment for PO {ctx['po_new']} through our "
            f"receiving desk. Dock hours are 7:00–14:00, Mon–Fri. All skids must be labelled with the PO and a packing "
            f"slip; deliveries without an appointment will be refused.\n\n{signoff(rng, 'formal')}\n")
    return f"Delivery appointment required – PO {ctx['po_new']}", body, []


def cust_resend_invoice(rng: random.Random, ctx: Ctx) -> Result:
    inv = ctx["invoice"]
    body = (f"{greet(rng, ctx.get('to_name'), ctx['tone'])}\n\nCould you please resend invoice {inv['invoice_number']}? "
            f"It doesn't seem to have made it into our AP inbox. Please send to {ctx['c'].get('ap_email') or ctx['c']['email']}.\n\n"
            f"{signoff(rng, ctx['tone'])}\n")
    return f"Please resend invoice {inv['invoice_number']}", body, []


def cust_billing_address(rng: random.Random, ctx: Ctx) -> Result:
    body = (f"{greet(rng, None, ctx['tone'])}\n\nPlease update our billing address for all future invoices to:\n\n"
            f"{ctx['c']['name']}\nAttn: Accounts Payable\n{ctx['c']['address']}\n\nShip-to address is unchanged.\n\n"
            f"{signoff(rng, ctx['tone'])}\n")
    return "Billing address update", body, []


def cust_vendor_portal(rng: random.Random, ctx: Ctx) -> Result:
    body = (f"{greet(rng, None, 'formal')}\n\nAs part of our AP modernization, all suppliers are required to register in "
            f"our supplier portal by the end of the month. Invoices not submitted through the portal after that date "
            f"may be delayed.\n\nYour vendor number: {ctx['c'].get('vendor_number')}\n\nRegistration instructions are "
            f"attached.\n\n{signoff(rng, 'formal')}\n")
    return "ACTION REQUIRED: Supplier portal registration", body, ["Supplier_Portal_Registration_Guide.pdf"]


def cust_samples(rng: random.Random, ctx: Ctx) -> Result:
    body = (f"{greet(rng, ctx.get('to_name'), ctx['tone'])}\n\nCould you send us a few blank samples of "
            f"{rng.choice(['B-flute and E-flute white board', '32ECT and 44ECT kraft', 'your display tray styles'])}? "
            f"Our design team wants to feel the stock before we commit.\n\n{signoff(rng, ctx['tone'])}\n")
    return "Sample request", body, []


def cust_statement(rng: random.Random, ctx: Ctx) -> Result:
    body = (f"{greet(rng, None, ctx['tone'])}\n\nOur auditors have asked for a statement of account as of month end. "
            f"Could you send one over when you get a chance?\n\n{signoff(rng, ctx['tone'])}\n")
    return "Statement of account request", body, []


def cust_coi(rng: random.Random, ctx: Ctx) -> Result:
    body = (f"{greet(rng, None, 'formal')}\n\nOur vendor compliance team requires an updated certificate of insurance "
            f"and food-contact compliance letter for corrugated packaging. Please send at your earliest convenience.\n\n"
            f"{signoff(rng, 'formal')}\n")
    return "Vendor compliance documents", body, []


CUSTOMER_OTHER_TEMPLATES = {"new_po": cust_new_po, "reorder": cust_reorder, "artwork": cust_artwork,
                            "proof_ok": cust_proof_ok, "lead_time": cust_lead_time, "delivery_appt": cust_delivery_appt,
                            "resend_invoice": cust_resend_invoice, "billing_address": cust_billing_address,
                            "vendor_portal": cust_vendor_portal, "samples": cust_samples, "statement": cust_statement,
                            "coi": cust_coi}


def staff_reply(rng: random.Random, staff_key: str, prev: dict[str, Any], kind: str) -> Result:
    """Northbound staff replying in a customer thread (quoted)."""
    st = S.STAFF[staff_key]
    text = {
        "resend_invoice": "Hi,\n\nNo problem – invoice re-sent to your AP address just now with the POD attached.",
        "new_po": "Thanks! PO received. Current lead time is about 10 business days after proof approval. I'll send the "
                  "proof today.",
        "lead_time": "Hi,\n\nWe're running about 8–12 business days on stock board. MOQ on printed work is 1,000 units.",
        "delivery_appt": "Booked for Thursday 9:00 AM, BOL and packing slip will travel with the skids.",
        "reorder": "Hi! Yes we can do that. I'll put it on the schedule and send a proof to confirm nothing changed.",
        "samples": "Sure – samples going out by courier tomorrow.",
        "statement": "Statement attached.",
        "billing_address": "Updated in our system, thanks.",
        "reminder_followup": "Following up on the below – could you confirm a payment date?",
    }.get(kind, "Thanks, noted.")
    subject = prev["subject"] if prev["subject"].lower().startswith("re:") else f"RE: {prev['subject']}"
    attach = ["Statement.pdf"] if kind == "statement" else []
    return subject, f"{text}\n\n{staff_signature(rng, staff_key)}{quote(prev)}", attach


def reminder_from_linda(rng: random.Random, inv: dict[str, Any], c: dict[str, Any], days_over: int) -> Result:
    body = (f"Hi {first(c['ap'][0]) if c.get('ap') else first(c['contact'][0])},\n\nI hope you're well. This is a "
            f"friendly reminder that invoice {inv['invoice_number']} (PO {inv['po_number']}) for {money(inv['amount'])} "
            f"was due on {d_long(inv['due_date'])} and is now {days_over} days past due.\n\nCould you let me know when "
            f"it's scheduled for payment? I've attached a copy of the invoice and the POD for convenience.\n\n"
            f"Thank you,\n\n{staff_signature(rng, 'linda')}")
    return f"Friendly reminder – invoice {inv['invoice_number']} past due", body, [f"{inv['invoice_number']}.pdf", "POD.pdf"]


# ----------------------------------------------------------------------------- supplier
# ctx: s (supplier cfg), bill (optional), tone


def sup_invoice(rng: random.Random, ctx: Ctx) -> Result:
    s, b = ctx["s"], ctx["bill"]
    body = (f"Dear Customer,\n\nPlease find attached invoice {b['reference']} dated {d_num(b['bill_date'])} for "
            f"{money(b['amount'])}.\n\nDescription: {b['description']}\nTerms: Net {s['terms']}\nDue date: "
            f"{d_num(b['due_date'])}\n\nThank you for your business.\n\n{s['name']} – Accounts Receivable\n")
    return f"Invoice {b['reference']} from {s['name']}", body, [pdf("Invoice", b["reference"])]


def sup_statement(rng: random.Random, ctx: Ctx) -> Result:
    s = ctx["s"]
    bills = ctx.get("open_bills") or []
    rows = "\n".join(f"  {b['reference']:<14}{d_num(b['bill_date']):<13}{d_num(b['due_date']):<13}{money(b['amount']):>12}"
                     for b in bills[:6]) or "  (no open items)"
    body = (f"Dear {S.BUSINESS['name']},\n\nPlease find your statement of account below.\n\n  {'Invoice':<14}{'Date':<13}"
            f"{'Due':<13}{'Amount':>12}\n{rows}\n\nPlease remit any past-due amounts at your earliest convenience.\n\n"
            f"{s['name']}\n")
    return f"Statement of Account – {S.BUSINESS['name']}", body, ["Statement.pdf"]


def sup_price_increase(rng: random.Random, ctx: Ctx) -> Result:
    s = ctx["s"]
    eff = ctx["effective"]
    body = (f"Valued Customer,\n\nDue to continued increases in recovered fibre, energy and freight costs, "
            f"{s['name']} will implement a price increase of +$45/ton on all linerboard and medium grades, "
            f"effective {d_long(eff)}.\n\nOrders shipped on or after this date will be invoiced at the new pricing. "
            f"Your sales representative will follow up with updated price sheets.\n\nWe appreciate your continued "
            f"partnership.\n\n{s['contact']}\nVice President, Sales\n{s['name']}\n")
    return f"Price Increase Notice – Effective {d_short(eff)}", body, ["Price_Increase_Letter.pdf"]


def sup_delivery_confirmation(rng: random.Random, ctx: Ctx) -> Result:
    s = ctx["s"]
    body = (f"Hi Raj,\n\nConfirming delivery of {rng.randint(12, 36)} skids "
            f"({rng.choice(['32ECT C-flute', '44ECT C-flute', 'E-flute white', 'kraft liner rolls'])}) on "
            f"{d_long(ctx['when'])}, window 7–9 AM. BOL # {rng.randint(700000, 799999)}.\n\n{s['contact']}\n{s['name']}\n")
    return f"Delivery confirmation – {d_short(ctx['when'])}", body, []


def sup_bol(rng: random.Random, ctx: Ctx) -> Result:
    bol = rng.randint(4400000, 4499999)
    body = (f"Shipment picked up from {S.BUSINESS['short']}, Kitchener.\n\nBOL: {bol}\nConsignee: "
            f"{ctx['consignee']}\nPieces: {rng.randint(2, 12)} skids\nWeight: {rng.randint(800, 6400)} lb\n"
            f"Estimated delivery: {d_short(ctx['when'])}\n\nSouthwestern Ontario Freight Lines – Dispatch\n")
    return f"BOL {bol} – pickup confirmation", body, [f"BOL_{bol}.pdf"]


def sup_ink_order(rng: random.Random, ctx: Ctx) -> Result:
    so = rng.randint(220000, 229999)
    body = (f"Hello,\n\nThank you for your order. Sales order {so} is confirmed:\n\n  - Process Cyan 20 kg\n"
            f"  - PMS 186 Red 15 kg\n  - Overprint varnish 40 kg\n\nShips {d_short(ctx['when'])}.\n\nPrimeFlex Inks Canada\n")
    return f"Order confirmation SO-{so}", body, []


def sup_overdue_reminder(rng: random.Random, ctx: Ctx) -> Result:
    s, b = ctx["s"], ctx["bill"]
    body = (f"Hello,\n\nOur records show invoice {b['reference']} for {money(b['amount'])} due {d_num(b['due_date'])} "
            f"remains unpaid. If payment has already been sent, please disregard this notice. Otherwise kindly "
            f"arrange payment at your earliest convenience.\n\n{s['name']} – Credit Department\n")
    return f"Payment reminder – invoice {b['reference']}", body, []


def sup_payment_thanks(rng: random.Random, ctx: Ctx) -> Result:
    s, b = ctx["s"], ctx["bill"]
    body = (f"Hi,\n\nWe received your payment of {money(b['amount'])} for invoice {b['reference']}. Thank you!\n\n"
            f"{s['name']} – Accounts Receivable\n")
    return f"Payment received – thank you ({b['reference']})", body, []


def sup_holiday_schedule(rng: random.Random, ctx: Ctx) -> Result:
    s = ctx["s"]
    body = (f"Dear Customer,\n\nPlease note our mill and customer service will be closed for the holidays from "
            f"December 24 to January 1. Last order cut-off for December delivery is December 15.\n\n{s['name']}\n")
    return f"{s['name']} – Holiday shipping schedule", body, []


def sup_die_proof(rng: random.Random, ctx: Ctx) -> Result:
    job = rng.randint(7700, 7999)
    body = (f"Raj,\n\nDie line proof for job {job} attached ({rng.choice(['display tray', 'mailer with insert', '6-pack carrier'])}). "
            f"Please sign off and we'll start cutting the rule. Lead time 5 business days after approval.\n\nWes\n"
            f"Precision Die & Plate\n")
    return f"Die line proof – job {job}", body, [f"Dieline_Job{job}.pdf"]


def sup_maintenance_visit(rng: random.Random, ctx: Ctx) -> Result:
    body = (f"Hi Raj,\n\nConfirming our technician will be on site {d_long(ctx['when'])} for the quarterly preventive "
            f"maintenance on the corrugator (single facer and glue unit). Please plan for 6 hours downtime.\n\n"
            f"Bill Novak\nCorrugator Services Ltd.\n")
    return "PM visit confirmation", body, []


def sup_utility_ebill(rng: random.Random, ctx: Ctx) -> Result:
    s, b = ctx["s"], ctx["bill"]
    body = (f"Your e-bill is ready.\n\nAccount: 44-{rng.randint(100000, 999999)}\nAmount due: {money(b['amount'])}\n"
            f"Due date: {d_num(b['due_date'])}\n\nYour payment will be withdrawn automatically on the due date "
            f"(pre-authorized debit).\n\n{s['name']}\n")
    return f"Your {s['name']} e-bill is ready", body, []


SUPPLIER_TEMPLATES = {"invoice": sup_invoice, "statement": sup_statement, "price_increase": sup_price_increase,
                      "delivery": sup_delivery_confirmation, "bol": sup_bol, "ink_order": sup_ink_order,
                      "overdue": sup_overdue_reminder, "thanks": sup_payment_thanks, "holiday": sup_holiday_schedule,
                      "die_proof": sup_die_proof, "maintenance": sup_maintenance_visit, "ebill": sup_utility_ebill}

# ----------------------------------------------------------------------------- noise
# Every noise template returns (from_name, from_address, subject, body, attachments, labels).

NoiseResult = tuple[str, str, str, str, list[str], list[str]]
PROMO = ["INBOX", "CATEGORY_PROMOTIONS"]
UPD = ["INBOX", "CATEGORY_UPDATES"]
SOCIAL = ["INBOX", "CATEGORY_SOCIAL"]


def n_newsletter(rng, fk) -> NoiseResult:
    topics = ["Containerboard prices hold steady as mills take downtime", "Why right-sizing boxes cuts freight spend",
              "E-commerce packaging: the unboxing arms race", "Recycled fibre supply tightens in Ontario",
              "5 ways to reduce die-cutting waste", "Flexo vs. digital for short runs"]
    t = rng.choice(topics)
    return ("BoxBoard Weekly", "news@boxboardweekly.com", f"BoxBoard Weekly: {t}",
            f"This week in corrugated:\n\n• {t}\n• Converter roundup: who's adding capacity\n• Job board\n\n"
            f"Read more on our site. Unsubscribe | Manage preferences", [], PROMO)


def n_tradeshow(rng, fk) -> NoiseResult:
    return ("BoxCon North 2027", "events@boxconnorth.ca", rng.choice([
        "Early-bird pricing ends Friday – BoxCon North Toronto", "Your exhibitor invitation: BoxCon North 2027",
        "See the latest flexo folder-gluers live at BoxCon North"]),
        "Join 4,000 packaging professionals in Toronto this spring. Exhibitor floor, live demos, and the Converter "
        "Innovation Awards.\n\nRegister now and save 30%.", [], PROMO)


def n_bank(rng, fk) -> NoiseResult:
    opt = rng.choice([
        ("Your monthly business statement is ready", "Your Pinecrest Commercial Bank statement for account ending 4471 "
         "is now available in Online Banking."),
        ("Scheduled maintenance this weekend", "Online Banking will be unavailable Sunday 1:00–5:00 AM ET for "
         "scheduled maintenance."),
        ("Security alert: new sign-in", "We noticed a new sign-in to Business Online Banking from Chrome on macOS. "
         "If this was you, no action is needed."),
        ("Your payment limits have been updated", "As requested, your daily EFT payment limit has been updated."),
    ])
    return ("Pinecrest Commercial Bank", "alerts@pinecrestbank.ca", opt[0], opt[1] + "\n\nPinecrest Commercial Bank. "
            "Do not reply to this email.", [], UPD)


def n_erp(rng, fk) -> NoiseResult:
    opt = rng.choice([("Nightly backup completed", "Your BoxWorks ERP database backup completed successfully."),
                      ("New in BoxWorks: AR ageing dashboard", "Track overdue invoices with the new ageing dashboard."),
                      ("Your BoxWorks ERP invoice is available", "Your monthly subscription invoice for $450.00 has "
                       "been charged to the card on file. This is a receipt; no action needed.")])
    return ("BoxWorks ERP", "noreply@boxworkserp.com", opt[0], opt[1] + "\n\n— The BoxWorks team", [], UPD)


def n_saas_receipt(rng, fk) -> NoiseResult:
    opt = rng.choice([
        ("Pixelboard Design", "receipts@pixelboard.io", "Your invoice from Pixelboard Design",
         f"Thanks for your payment! Invoice #PB-{rng.randint(100000, 999999)} – Pixelboard Pro (annual) – $179.88. "
         f"Payment received via Visa ending 2210."),
        ("ProLink", "billing@prolinkhq.com", "Payment received – your ProLink Premium subscription",
         "We've received your payment of $39.99 for ProLink Premium Business. Your next billing date is next month."),
        ("CloudFax", "billing@cloudfaxly.com", "Receipt for your payment", "Payment of $12.00 received. Invoice "
         "attached for your records."),
        ("Shipwise Labels", "hello@shipwiselabels.com", "Your Shipwise invoice is ready", "Invoice SW-88213 for "
         "$64.50 (label credits) has been paid automatically."),
    ])
    return opt[0], opt[1], opt[2], opt[3], [f"Invoice_{rng.randint(1000, 9999)}.pdf"] if rng.random() < 0.5 else [], UPD


def n_social(rng, fk) -> NoiseResult:
    opt = rng.choice([f"{rng.randint(3, 19)} people viewed your company page this week",
                      f"{fk.name()} wants to connect", "You appeared in 12 searches",
                      "Congratulate Raj Patel on 6 years at Northbound Box & Print"])
    return ("ProLink", "notifications@prolinkhq.com", opt, f"{opt}.\n\nSee who's engaging on ProLink.", [], SOCIAL)


def n_equipment(rng, fk) -> NoiseResult:
    m = rng.choice(["refurbished 66\" rotary die-cutter", "4-colour flexo folder-gluer", "used corrugator single facer",
                    "automatic strapping line"])
    return ("Midwest Converting Equipment", "sales@midwestconvertingequip.com", f"Just in: {m} – financing available",
            f"We just took in a {m} in excellent condition. Low hours, can be seen under power.\n\nLease-to-own from "
            f"$2,900/month. Reply for spec sheet.", ["SpecSheet.pdf"] if rng.random() < 0.4 else [], PROMO)


def n_webinar(rng, fk) -> NoiseResult:
    t = rng.choice(["Cash flow forecasting for manufacturers", "Reducing board waste with nesting software",
                    "Ontario payroll changes for 2027", "Getting paid faster: B2B payment terms that work"])
    return ("Grand River Business Association", "events@grbusinessassoc.ca", f"Webinar: {t}",
            f"Free for members. Thursday at noon.\n\n{t} — practical tips from local experts.\n\nRegister here.", [], PROMO)


def n_internal(rng, fk) -> NoiseResult:
    who = rng.choice(S.SHOP_FLOOR)
    key = rng.choice(["shift", "safety", "forklift", "dieroom", "lunch", "party", "parking", "vacation", "tapegun",
                      "boiler"])
    subj, body = {
        "shift": ("shift swap thurs?", f"anyone want to swap thursday night for saturday day? let me know\n\n{who}"),
        "safety": ("Monthly safety meeting – Tuesday 7:15 AM", "Reminder: monthly safety meeting in the lunchroom. "
                   "Topic: lockout/tagout on the die-cutter. Attendance mandatory.\n\nRaj"),
        "forklift": ("Forklift certification renewals", "Kevin, Ana and Luis – your forklift certs expire this month. "
                     "Trainer is booked for the 14th.\n\nRaj"),
        "dieroom": ("who left the die room open", "Die room was unlocked overnight AGAIN. Please lock it, there are "
                    "$40k of dies in there.\n\nRaj"),
        "lunch": ("Pizza Friday 🍕", f"Pizza in the lunchroom Friday for hitting the on-time shipping target. Nice work "
                  f"everyone!\n\nDaniel"),
        "party": ("Holiday party RSVP", "Please RSVP to Linda by the 10th for the holiday party. Plus-ones welcome."),
        "parking": ("Parking lot plowing", "Plow contractor will be in at 5 AM after snowfalls – please don't park by "
                    "the loading dock overnight."),
        "vacation": ("vacation request", f"Hi Raj, I'd like to request Dec 29–31 off. Thanks, {who}"),
        "tapegun": ("tape guns", "Whoever borrowed both tape guns from shipping, please return them 🙏\n\nShipping"),
        "boiler": ("boiler pressure low again", f"Boiler pressure dropped to 90 psi around 2 AM, restarted it. Might "
                   f"need Corrugator Services to look.\n\n{who}"),
    }[key]
    staff = rng.choice(["raj", "daniel", "linda", "shipping"])
    sender = (who, S.alias(who.split()[0].lower())) if key in ("shift", "vacation", "boiler") else \
        (S.STAFF[staff]["name"], S.STAFF[staff]["email"])
    return sender[0], sender[1], subj, body, [], ["INBOX"]


def n_spam(rng, fk) -> NoiseResult:
    opt = rng.choice([
        ("Congratulations! You've been selected", "Claim your $500 gift card now. Limited time!", []),
        ("Grow your traffic 300% – SEO for manufacturers", "We help industrial companies rank #1 on search. Book a call.", []),
        ("Overdue invoice #INV-2291 attached", "Please see attached overdue invoice and remit payment today to avoid "
         "late fees.", ["INV-2291.html"]),
        ("Your package could not be delivered", "We attempted delivery of your parcel. Pay the $2.99 redelivery fee "
         "to reschedule.", []),
        ("Crypto treasury for your business", "Earn 18% APY on idle business cash. Act now.", []),
        ("RE: payment", "Kindly find attached the payment confirmation for your review.", ["Payment_Confirmation.zip"]),
    ])
    addr = f"{fk.user_name()}@{rng.choice(['mailer-pro.top', 'bizdeals.xyz', 'secure-notice.info', 'promo-hub.biz'])}"
    return fk.name(), addr, opt[0], opt[1], opt[2], ["INBOX"]


def n_recruiter(rng, fk) -> NoiseResult:
    name = fk.name()
    role = rng.choice(["Production Supervisor", "Plant Manager", "Controller", "Estimator"])
    return (name, f"{first(name).lower()}@talentbridgerecruiting.ca", f"Candidates for your {role} search",
            f"Hi Daniel,\n\nI have three strong {role} candidates with corrugated experience. Open to a quick call this "
            f"week?\n\n{name}\nTalentBridge Recruiting", [], ["INBOX"])


def n_office(rng, fk) -> NoiseResult:
    return ("Gridline Office Supply", "deals@gridlineoffice.ca", rng.choice([
        "20% off toner this week only", "Your weekly deals are here", "Free delivery on orders over $99"]),
        "Stock up on essentials. Shop now.", [], PROMO)


def n_survey(rng, fk) -> NoiseResult:
    return ("Canadian Corrugated Converters Assoc.", "survey@cccassoc.ca", "2027 wage & benefits survey – 10 minutes",
            "Help us benchmark wages across Canadian converters. Participants receive the full report free.", [], PROMO)


def n_sponsor(rng, fk) -> NoiseResult:
    name = fk.name()
    return (name, f"{first(name).lower()}.{rng.randint(10, 99)}@gmail.com", "Sponsorship – Trillium Thunder U13 hockey",
            f"Hi,\n\nI'm a parent volunteer with our U13 hockey team. Would {S.BUSINESS['short']} consider a $250 jersey "
            f"sponsorship this season?\n\nThanks so much,\n{name}", [], ["INBOX"])


def n_insurance_promo(rng, fk) -> NoiseResult:
    return ("Maplecrest Commercial Insurance", "marketing@maplecrestinsurance.ca", "Is your business interruption "
            "cover up to date?", "A press breakdown can halt production for weeks. Review your coverage with your "
            "broker.", [], PROMO)


def n_courier(rng, fk) -> NoiseResult:
    trk = f"PN{rng.randint(10 ** 9, 10 ** 10 - 1)}CA"
    return ("ParcelNorth", "tracking@parcelnorth.ca", f"Your shipment {trk} is out for delivery",
            f"Tracking {trk}: out for delivery today. Signature may be required.", [], UPD)


def n_payroll_provider(rng, fk) -> NoiseResult:
    return ("PayWell Payroll Services", "noreply@paywellpayroll.ca", rng.choice([
        "Payroll processed successfully", "Reminder: payroll submission deadline is Wednesday 5 PM",
        "T4 season is coming – review employee addresses"]),
        "Log in to PayWell to review your payroll register. This is an automated message.", [], UPD)


def n_cra(rng, fk) -> NoiseResult:
    return ("My Business Account", "notification@cra-arc.gc.ca", "You have a new message in My Business Account",
            "There is new mail for your business in My Business Account. Sign in to view it. For security reasons "
            "the message is not included in this email.", [], UPD)


NOISE_TEMPLATES = [n_newsletter, n_tradeshow, n_bank, n_erp, n_saas_receipt, n_social, n_equipment, n_webinar,
                   n_internal, n_internal, n_internal, n_spam, n_spam, n_recruiter, n_office, n_survey, n_sponsor,
                   n_insurance_promo, n_courier, n_payroll_provider, n_cra, n_newsletter, n_saas_receipt, n_bank]
