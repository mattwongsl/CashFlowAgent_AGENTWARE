"""ALL story constants for the Northbound Box & Print demo live here.

Change the story here, never in the generators. Everything is fictional: companies, people,
domains, corporation numbers and amounts are invented.

Dates are relative to TODAY (the real date when the seed runs) so the demo always looks fresh.
Set SEED_TODAY=YYYY-MM-DD to reproduce a run for a specific date.
"""
from __future__ import annotations

import os
from datetime import date, timedelta

from dotenv import load_dotenv

load_dotenv()

SEED = 42


def _today() -> date:
    override = os.getenv("SEED_TODAY")
    return date.fromisoformat(override) if override else date.today()


TODAY: date = _today()
HISTORY_DAYS = 365          # bank history
HORIZON_WEEKS = 13          # forecast horizon
EMAIL_HISTORY_DAYS = 60     # inbox depth
ORDER_BOOK_DAYS = 63        # confirmed future orders (draft invoices) run 9 weeks ahead
HST_RATE = 0.13
TIMEZONE = "America/Toronto"

# ----------------------------------------------------------------------------- the business

INBOX = (os.getenv("BUSINESS_EMAIL") or "northboundbox@gmail.com").strip()


def alias(tag: str) -> str:
    """Gmail plus-alias on the single real inbox, e.g. northboundbox+linda@gmail.com."""
    local, domain = INBOX.split("@", 1)
    return f"{local}+{tag}@{domain}"


BUSINESS = {
    "name": os.getenv("BUSINESS_NAME") or "Northbound Box & Print Ltd.",
    "short": "Northbound Box & Print",
    "email": INBOX,
    "currency": os.getenv("CURRENCY") or "CAD",
    "address": "455 Trillium Drive, Unit 7, Kitchener, ON N2R 1J9",
    "phone": "519-555-0148",
    "hst_number": "81427 5390 RT0001",
    "website": "northboundbox.ca",
    "staff_count": 22,
}

STAFF = {
    "daniel": {"name": "Daniel Okafor", "title": "Owner / General Manager", "email": alias("daniel"), "ext": "101"},
    "marta": {"name": "Marta Kowalski", "title": "Sales Representative", "email": alias("marta"), "ext": "104"},
    "raj": {"name": "Raj Patel", "title": "Production Manager", "email": alias("raj"), "ext": "110"},
    "linda": {"name": "Linda Chen", "title": "Bookkeeper (part-time)", "email": alias("linda"), "ext": "102"},
    "shipping": {"name": "Shipping Desk", "title": "Shipping & Receiving", "email": alias("shipping"), "ext": "120"},
    "accounts": {"name": "Northbound Accounts", "title": "Accounts Receivable", "email": INBOX, "ext": "102"},
}
# Shop-floor names used in internal noise emails.
SHOP_FLOOR = ["Kevin Dubois", "Ana Souza", "Tom Reilly", "Mo Haddad", "Jas Gill", "Brenda Holt",
              "Luis Ortega", "Sam Whitaker", "Ivy Tran", "Pete Lachance"]

# ----------------------------------------------------------------------------- customers
# lateness: mixture of (weight, mean_days_late, std_days_late) sampled per paid invoice.
# cadence: days between orders (uniform range). order_subtotal: CAD before HST (uniform range).
# po: format string for THIS customer's PO numbers; {n} increments, {yy} = 2-digit year.

CUSTOMERS = [
    {"key": "hopfield", "name": "Hopfield Brewing Co.", "segment": "craft_brewery", "terms": 30,
     "method": "eft", "profile": "on_time", "lateness": [(1.0, 0, 2)],
     "contact": ("Tyler Brandt", "Operations Manager"), "email": "ops@hopfieldbrewing.ca",
     "ap": ("Jess Moreau", "Office Manager"), "ap_email": "finance@hopfieldbrewing.ca",
     "domain": "hopfieldbrewing.ca", "vendor_number": None, "company_number": "2618804",
     "large": False, "cadence": (14, 22), "order_subtotal": (6800, 13600),
     "skus": ["CAR-6PK-355-2C", "CAR-6PK-473-2C", "CAR-4PK-473-4C", "RSC-12108-32C-K1", "INS-DC-BTL12"],
     "po": "HB-{n:04d}", "po_start": 1180, "tone": "casual", "phone": "519-555-0193",
     "address": "88 Brewer's Lane, Guelph, ON N1H 3K2"},
    {"key": "grandriver", "name": "Grand River Cider House", "segment": "craft_brewery", "terms": 30,
     "method": "eft", "profile": "slightly_late", "lateness": [(1.0, 7, 4)],
     "contact": ("Sophie Lindqvist", "Co-owner"), "email": "sophie@grandrivercider.ca",
     "ap": None, "ap_email": None, "domain": "grandrivercider.ca", "vendor_number": None,
     "company_number": "2730411", "large": False, "cadence": (20, 30), "order_subtotal": (4900, 10700),
     "seasonal": {8: 1.7, 9: 1.8, 10: 1.6, 11: 1.3}, "seasonal_cadence": {8: 0.6, 9: 0.6, 10: 0.7},
     "skus": ["CAR-4PK-473-4C", "CAR-6PK-355-2C", "RSC-12108-32C-K1", "INS-DC-BTL12"],
     "po": "GRC-{yy}{n:03d}", "po_start": 140, "tone": "casual", "phone": "519-555-0127",
     "address": "1420 Orchard Rd, Elora, ON N0B 1S0"},
    {"key": "littleoak", "name": "Little Oak Candle Co.", "segment": "ecommerce_brand", "terms": 15,
     "method": "credit_card", "profile": "on_time", "lateness": [(1.0, 1, 2)],
     "contact": ("Hannah Pryce", "Founder"), "email": "hello@littleoakcandle.com",
     "personal_email": "hannah.pryce.candles@gmail.com",
     "ap": None, "ap_email": None, "domain": "littleoakcandle.com", "vendor_number": None,
     "company_number": "2894077", "large": False, "cadence": (16, 23), "order_subtotal": (3100, 7300),
     "skus": ["MLR-963-E-W2", "MLR-12104-E-W2", "INS-DC-CANDLE", "INS-DC-MLR12"],
     "po": "LOC-{n:04d}", "po_start": 312, "tone": "casual", "phone": "226-555-0164",
     "address": "22 Willow St, Stratford, ON N5A 3T1"},
    {"key": "pawsome", "name": "Pawsome Treats Inc.", "segment": "ecommerce_brand", "terms": 30,
     "method": "eft", "profile": "slightly_late", "lateness": [(1.0, 9, 4)],
     "contact": ("Derek Osei", "Supply Chain Coordinator"), "email": "derek@pawsometreats.ca",
     "ap": ("Nadia Petrova", "Accounts Payable"), "ap_email": "ap@pawsometreats.ca",
     "domain": "pawsometreats.ca", "vendor_number": None, "company_number": "2771259",
     "large": False, "cadence": (22, 32), "order_subtotal": (7300, 14300),
     "skus": ["MLR-12104-E-W2", "MLR-14106-E-W2", "RSC-161212-32C-K1", "INS-DC-MLR12"],
     "po": "PO-{n:05d}", "po_start": 48120, "tone": "casual", "phone": "905-555-0181",
     "address": "310 Industrial Pkwy S, Unit 4, Aurora, ON L4G 3V6"},
    {"key": "lakeshore", "name": "Lakeshore Coffee Roasters", "segment": "food_producer", "terms": 30,
     "method": "eft", "profile": "on_time", "lateness": [(1.0, 1, 2)],
     "contact": ("Priya Raman", "Production Lead"), "email": "priya@lakeshorecoffee.ca",
     "ap": ("Colin Burke", "Controller"), "ap_email": "accounting@lakeshorecoffee.ca",
     "domain": "lakeshorecoffee.ca", "vendor_number": None, "company_number": "2457730",
     "large": False, "cadence": (26, 39), "order_subtotal": (7800, 16200),
     "skus": ["CTN-COFFEE-340-2C", "RSC-1086-32C-K1", "RSC-12108-32C-K1", "MLR-963-E-W2"],
     "po": "LCR-{n:04d}", "po_start": 2210, "tone": "neutral", "phone": "905-555-0152",
     "address": "75 Harbour St, Port Dover, ON N0A 1N0"},
    {"key": "mapleleaf", "name": "Maple Leaf Preserves", "segment": "food_producer", "terms": 30,
     "method": "cheque", "profile": "erratic", "lateness": [(0.8, 2, 3), (0.2, 48, 10)],
     "contact": ("Gord Mitchell", "Owner"), "email": "gord@mapleleafpreserves.ca",
     "personal_email": "gordmitchell1962@gmail.com",
     "ap": None, "ap_email": None, "domain": "mapleleafpreserves.ca", "vendor_number": None,
     "company_number": "1893362", "large": False, "cadence": (26, 39), "order_subtotal": (8800, 17600),
     "skus": ["CTN-JAR-250-4C", "INS-DC-JAR6", "RSC-12108-32C-K1", "RSC-1086-32C-K1"],
     "po": "MLP{n:05d}", "po_start": 10455, "tone": "casual", "phone": "519-555-0109",
     "address": "6 Mill Rd, St. Jacobs, ON N0B 2N0"},
    {"key": "kindred", "name": "Kindred Skin Botanicals", "segment": "cosmetics", "terms": 30,
     "method": "eft", "profile": "slightly_late", "lateness": [(1.0, 6, 3)],
     "contact": ("Amara Nwosu", "Brand & Packaging Manager"), "email": "amara@kindredskin.com",
     "ap": ("Felix Wu", "Finance Associate"), "ap_email": "payables@kindredskin.com",
     "domain": "kindredskin.com", "vendor_number": None, "company_number": "2802916",
     "large": False, "cadence": (22, 32), "order_subtotal": (7500, 15000), "plate_prob": 0.35,
     "skus": ["CTN-SERUM-30-4C", "CTN-JAR-250-4C", "INS-DC-JAR6", "MLR-963-E-W2"],
     "po": "KSB-PO-{n:04d}", "po_start": 731, "tone": "neutral", "phone": "416-555-0175",
     "address": "1188 Dundas St W, Suite 300, Toronto, ON M6J 1X5"},
    {"key": "freshmart", "name": "FreshMart Grocers Ltd.", "segment": "retail_chain", "terms": 60,
     "method": "vendor_portal", "profile": "very_late", "lateness": [(1.0, 32, 8)],
     "contact": ("Karen Whitfield", "Category Buyer – Packaging & Supplies"),
     "email": "karen.whitfield@freshmartgrocers.ca",
     "ap": ("Brian Taggart", "Accounts Payable Clerk"), "ap_email": "ap@freshmartgrocers.ca",
     "domain": "freshmartgrocers.ca", "vendor_number": "V-0048213", "company_number": "1186459",
     "large": True, "cadence": (36, 43), "order_subtotal": (13300, 31000), "max_qty": 60000,
     "price_factor": 0.93,
     "skus": ["DT-FS-4C", "DT-SHELF-4C", "DT-COUNTER-4C"],
     "po": "4500{n:06d}", "po_start": 219810, "tone": "formal", "phone": "905-555-0100 ext. 4410",
     "address": "2500 Meadowvale Blvd, Mississauga, ON L5N 7W4"},
    {"key": "valley", "name": "Valley Hardware Supply", "segment": "distributor", "terms": 45,
     "method": "cheque", "profile": "very_late", "lateness": [(1.0, 28, 10)],
     "contact": ("Steve Kowalchuk", "Purchasing Manager"), "email": "steve@valleyhardware.ca",
     "ap": ("Donna Reyes", "AP Supervisor"), "ap_email": "ap@valleyhardware.ca",
     "domain": "valleyhardware.ca", "vendor_number": "VND-2291", "company_number": "1544023",
     "large": False, "cadence": (34, 47), "order_subtotal": (15000, 27300),
     "skus": ["RSC-161212-32C-K1", "RSC-201616-44C-K2", "RSC-181212-44C-K1", "RSC-12108-32C-K1"],
     "po": "VH-{yy}-{n:04d}", "po_start": 3305, "tone": "formal", "phone": "519-555-0133",
     "address": "4040 King St E, Cambridge, ON N3H 3N3"},
    {"key": "ocd", "name": "Ontario Craft Distributors", "segment": "distributor", "terms": 30,
     "method": "eft", "profile": "slightly_late", "lateness": [(1.0, 5, 3)],
     "contact": ("Mike Fraser", "Procurement Lead"), "email": "mike.fraser@ontariocraftdist.ca",
     "ap": ("Tanya Lebrun", "Payables Coordinator"), "ap_email": "payables@ontariocraftdist.ca",
     "domain": "ontariocraftdist.ca", "vendor_number": "S10442", "company_number": "2350187",
     "large": False, "cadence": (34, 47), "order_subtotal": (17600, 29900),
     "skus": ["CAR-6PK-355-2C", "CAR-6PK-473-2C", "RSC-12108-32C-K1", "RSC-161212-32C-K1"],
     "po": "OCD{n:06d}", "po_start": 118340, "tone": "formal", "phone": "905-555-0166",
     "address": "900 Rutherford Rd, Unit 12, Vaughan, ON L4K 0E3"},
    {"key": "riverside", "name": "Riverside Bakery & Deli", "segment": "local_business", "terms": 15,
     "method": "cheque", "profile": "on_time", "lateness": [(1.0, 0, 2)],
     "contact": ("Lucia Ferreira", "Owner"), "email": "lucia@riversidebakery.ca",
     "ap": None, "ap_email": None, "domain": "riversidebakery.ca", "vendor_number": None,
     "company_number": "2219954", "large": False, "cadence": (20, 30), "order_subtotal": (1600, 3500),
     "freight_prob": 0.0,
     "skus": ["RSC-1086-32C-K1", "MLR-963-E-W2", "INS-DC-CANDLE"],
     "po": "RBD-{n:03d}", "po_start": 88, "tone": "casual", "phone": "519-555-0118",
     "address": "17 Queen St S, Kitchener, ON N2G 1V6"},
    {"key": "huron", "name": "Huron Home Goods", "segment": "ecommerce_brand", "terms": 30,
     "method": "eft", "profile": "slightly_late", "lateness": [(1.0, 6, 3)],
     "contact": ("Jordan Blake", "Operations"), "email": "jordan@huronhomegoods.com",
     "ap": ("Ellie Novak", "Bookkeeper"), "ap_email": "accounts@huronhomegoods.com",
     "domain": "huronhomegoods.com", "vendor_number": None, "company_number": "2665108",
     "large": False, "cadence": (22, 32), "order_subtotal": (6200, 12700),
     "skus": ["MLR-14106-E-W2", "MLR-1086-B-W2", "RSC-161212-32C-K1", "INS-DC-MLR12"],
     "po": "HHG-{n:05d}", "po_start": 20410, "tone": "neutral", "phone": "519-555-0177",
     "address": "51 Main St, Goderich, ON N7A 1M2"},
    {"key": "northernharvest", "name": "Northern Harvest Foods Inc.", "segment": "distributor", "terms": 45,
     "method": "eft", "profile": "new_no_history", "lateness": [(1.0, 0, 0)],
     "contact": ("Elaine Fortier", "Director of Procurement"),
     "email": "elaine.fortier@northernharvestfoods.ca",
     "ap": ("Raymond Cho", "AP Specialist"), "ap_email": "accountspayable@northernharvestfoods.ca",
     "domain": "northernharvestfoods.ca", "vendor_number": "100387", "company_number": "5013287",
     "large": True, "cadence": None, "order_subtotal": None, "max_qty": 60000,
     "skus": ["RSC-201616-44C-K2", "RSC-181212-44C-K1", "DT-FS-4C"],
     "po": "NHF-{n:06d}", "po_start": 770415, "tone": "formal", "phone": "705-555-0140",
     "address": "1 Harvest Way, Barrie, ON L4N 9X1"},
]

# ----------------------------------------------------------------------------- story invoices
# Forced orders: day offsets relative to TODAY (negative = past). `total` is incl. HST; None =
# sized like a normal order. Natural orders within `clear_days` of a forced one are dropped.

STORY_ORDERS = {
    "freshmart": {"clear_window": (-100, 12), "orders": [
        {"tag": "freshmart_overdue", "issued": -82, "total": 17950},   # 22 days overdue today
        {"tag": "freshmart_big", "issued": -35, "total": 33900},       # Net 60 → due ~week 4
        {"tag": "freshmart_recent", "issued": -6, "total": 21400},
    ]},
    "northernharvest": {"orders": [
        {"tag": "northern_harvest_first", "issued": -7, "total": 40680},  # first-ever order
    ]},
    "kindred": {"clear_window": (-34, -18), "orders": [
        {"tag": "kindred_disputed", "issued": -26, "total": None, "status": "disputed",
         "fixed_lines": [("CTN-SERUM-30-4C", 8000), ("CHG-PLATE", 1)]},
    ]},
    "hopfield": {"clear_window": (-26, 0), "orders": [
        {"tag": "hopfield_a", "issued": -19, "total": None},
        {"tag": "hopfield_b", "issued": -9, "total": None},
    ]},
    "valley": {"clear_window": (-90, -40), "orders": [
        {"tag": "valley_overdue", "issued": -69, "total": None},       # due -24, reminder thread
    ]},
    "mapleleaf": {"clear_window": (-55, -25), "orders": [
        {"tag": "mapleleaf_overdue", "issued": -41, "total": 12430},   # promise from personal Gmail
    ]},
    "ocd": {"clear_window": (-48, -18), "orders": [
        {"tag": "ocd_open", "issued": -33, "total": None},             # held-back remittance (drip)
    ]},
}
# One historic dispute that was short-paid (crushed pallet): status partially_paid.
SHORT_PAY = {"customer": "pawsome", "paid_window": (-45, -14), "fraction": 1 / 6,
             "reason": "1 of 6 skids crushed on delivery"}
KINDRED_DISPUTE = {"cartons_wrong": 1200, "cartons_total": 8000}

# ----------------------------------------------------------------------------- suppliers & costs

SUPPLIERS = [
    {"key": "greatlakes", "name": "Great Lakes Containerboard", "contact": "Rick Halvorsen",
     "email": "billing@glcontainerboard.ca", "rep_email": "rick.halvorsen@glcontainerboard.ca",
     "category": "linerboard", "terms": 30, "bill_category": "raw_materials",
     "every": (13, 15), "amount": (17000, 27000), "ref": "INV-{n:06d}", "ref_start": 418200,
     "bank": "EFT DEBIT GREAT LAKES CONTAINERBOARD"},
    {"key": "atlantic", "name": "Atlantic Paper Mills", "contact": "Joanne Pelletier",
     "email": "ar@atlanticpapermills.com", "rep_email": "j.pelletier@atlanticpapermills.com",
     "category": "linerboard", "terms": 45, "bill_category": "raw_materials",
     "every": (20, 22), "amount": (14000, 21000), "ref": "APM{n:07d}", "ref_start": 2207410,
     "bank": "EFT DEBIT ATLANTIC PAPER MILLS"},
    {"key": "primeflex", "name": "PrimeFlex Inks Canada", "contact": "Dana Kowal",
     "email": "orders@primeflexinks.ca", "rep_email": "dana.kowal@primeflexinks.ca",
     "category": "ink", "terms": 45, "bill_category": "ink",
     "every": (26, 34), "amount": (1500, 4000), "ref": "PF-{n:05d}", "ref_start": 60812,
     "bank": "EFT DEBIT PRIMEFLEX INKS"},
    {"key": "bondtech", "name": "BondTech Adhesives", "contact": "Gary Simmons",
     "email": "accounts@bondtechadhesives.com", "rep_email": "gary@bondtechadhesives.com",
     "category": "adhesive", "terms": 30, "bill_category": "adhesive",
     "every": (26, 34), "amount": (800, 2200), "ref": "BT{n:05d}", "ref_start": 33190,
     "bank": "EFT DEBIT BONDTECH ADHESIVES"},
    {"key": "precision", "name": "Precision Die & Plate", "contact": "Wes Tremblay",
     "email": "invoices@precisiondieplate.ca", "rep_email": "wes@precisiondieplate.ca",
     "category": "tooling", "terms": 30, "bill_category": "tooling",
     "every": (12, 26), "amount": (600, 3500), "ref": "PDP-{n:04d}", "ref_start": 7715,
     "bank": "EFT DEBIT PRECISION DIE & PLATE"},
    {"key": "swofreight", "name": "Southwestern Ontario Freight Lines", "contact": "Carla Mendes",
     "email": "billing@swofreight.ca", "rep_email": "dispatch@swofreight.ca",
     "category": "freight", "terms": 45, "bill_category": "freight",
     "every": (13, 15), "amount": (900, 3000), "ref": "SWO{n:06d}", "ref_start": 551020,
     "bank": "EFT DEBIT SW ONTARIO FREIGHT"},
    {"key": "pallets", "name": "Grand Valley Pallet Co.", "contact": "Hank Visser",
     "email": "office@grandvalleypallet.ca", "rep_email": "hank@grandvalleypallet.ca",
     "category": "pallets", "terms": 30, "bill_category": "pallets",
     "every": (27, 33), "amount": (400, 1200), "ref": "GV-{n:04d}", "ref_start": 2290,
     "bank": "CHQ 00{n} GRAND VALLEY PALLET"},
    {"key": "hydro", "name": "Tri-County Hydro Services", "contact": "Customer Care",
     "email": "ebilling@tricountyhydro.ca", "rep_email": "ebilling@tricountyhydro.ca",
     "category": "utilities", "terms": 21, "bill_category": "utilities", "monthly_day": 18,
     "amount": (5100, 5900), "ref": "TCH-{n:07d}", "ref_start": 8812004, "recurring": True,
     "bank": "PAD TRI-COUNTY HYDRO"},
    {"key": "gas", "name": "Conestoga Gas Utility", "contact": "Billing",
     "email": "ebill@conestogagas.ca", "rep_email": "ebill@conestogagas.ca",
     "category": "utilities", "terms": 21, "bill_category": "utilities", "monthly_day": 22,
     "amount": (900, 1500), "ref": "CGU{n:07d}", "ref_start": 4410552, "recurring": True,
     "winter_factor": 1.35, "bank": "PAD CONESTOGA GAS"},
    {"key": "corrugator", "name": "Corrugator Services Ltd.", "contact": "Bill Novak",
     "email": "service@corrugatorservices.ca", "rep_email": "bill.novak@corrugatorservices.ca",
     "category": "maintenance", "terms": 30, "bill_category": "maintenance",
     "every": (40, 75), "amount": (1500, 6000), "ref": "CS-{n:05d}", "ref_start": 10477,
     "bank": "EFT DEBIT CORRUGATOR SERVICES"},
    {"key": "erp", "name": "BoxWorks ERP Cloud", "contact": "Billing Team",
     "email": "billing@boxworkserp.com", "rep_email": "support@boxworkserp.com",
     "category": "software", "terms": 0, "bill_category": "software", "monthly_day": 5,
     "amount": (450, 450), "ref": "BW-{n:06d}", "ref_start": 300112, "recurring": True,
     "bank": "VISA PMT BOXWORKS ERP"},
    {"key": "insurance", "name": "Maplecrest Commercial Insurance", "contact": "Policy Services",
     "email": "billing@maplecrestinsurance.ca", "rep_email": "service@maplecrestinsurance.ca",
     "category": "insurance", "terms": 0, "bill_category": "insurance", "monthly_day": 10,
     "amount": (2800, 2800), "ref": "MCI-POL-{n:04d}", "ref_start": 1001, "recurring": True,
     "bank": "PAD MAPLECREST INSURANCE"},
]

# Fixed obligations with no supplier row.
PAYROLL = {"amount_mean": 38000, "amount_std": 900, "bank": "PAYROLL PAYWELL SVCS",
           "provider": "PayWell Payroll Services"}
PAYROLL_REMITTANCE = {"amount_mean": 14000, "amount_std": 450, "bank": "PAD CRA PAYROLL SOURCE DED"}
RENT = {"amount": 11500, "day": 1, "landlord": "Kingsdale Industrial Properties",
        "bank": "EFT DEBIT KINGSDALE IND PROPERTIES"}
HST_REMITTANCE = {"amount_mean": 23500, "amount_std": 1800, "gap_amount": 24600, "bank": "PAD CRA HST"}
LOAN = {"amount": 6200, "day_offset_from_anchor": 14, "lender": "Pinecrest Equipment Finance",
        "bank": "LOAN PMT PINECREST EQUIP FIN",
        "description": "Equipment loan – flexo printer-slotter (Pinecrest Equipment Finance)"}
BANK_NAME = "Pinecrest Commercial Bank"

# A one-off history event that produces the plausible "dip near zero".
HISTORY_DIP_EVENT = {"day": -196, "supplier": "corrugator", "amount": 9800,
                     "description": "Emergency rebuild – corrugator glue unit and bridge drive"}

MISC_BANK = {
    "monthly_fee": 65.00,
    "card_merchants": ["KITCHENER INDUSTRIAL SUPPLY", "GRIDLINE OFFICE DEPOT", "TRILLIUM FUEL #22",
                       "SAFETYFIRST WORKWEAR", "WATERLOO TOOL & FASTENER", "CANUCK COURIER"],
    "card_amount": (35, 640),
    "card_per_month": (2, 5),
}

CREDIT_FACILITIES = [
    {"type": "overdraft", "provider": "Pinecrest Commercial Bank", "limit_amount": 50000,
     "annual_rate": 0.095, "fee_pct": None,
     "notes": "Business operating overdraft. 9.5% annual on the drawn balance, $25/month standby fee. "
              "Draws are same-day; no per-draw fee."},
    {"type": "invoice_finance", "provider": "LedgerLift Capital", "limit_amount": 120000,
     "annual_rate": None, "fee_pct": 0.025,
     "notes": "Advances 85% of approved invoices (creditworthy B2B debtors, < 90 days old). "
              "Fee 2.5% of the invoice value per 30 days outstanding; balance less fees paid when the customer pays."},
    {"type": "early_payment_discount", "provider": "Northbound (offered to customers)", "limit_amount": None,
     "annual_rate": None, "fee_pct": 0.02,
     "notes": "Offer '2/10 net 30': customer takes a 2% discount if paid within 10 days of the offer/invoice."},
]

# ----------------------------------------------------------------------------- the cash gap
# The gap anchor: HST, payroll, payroll remittance and a big linerboard bill all land in the
# 5th forecast week (rent on the 1st lands somewhere in weeks 5–8, inside the trough).
GAP_ANCHOR_DAYS = [31, 38, 45]   # days after TODAY to try, in order (weeks 5, 6, 7)
GAP_LINERBOARD = {"supplier": "greatlakes",
                  "description": "Linerboard – 44ECT C-flute sheets, 40 skids (winter stock-up, extended terms)"}
# Free fix: supplier bills that are scheduled to be paid 5–14 days before they are due.
EARLY_BILLS = [
    {"supplier": "atlantic", "amount": 11800, "due_after_anchor": 6, "early_by": 9,
     "description": "Kraft linerboard 42lb, 18 rolls"},
    {"supplier": "atlantic", "amount": 9650, "due_after_anchor": 9, "early_by": 12,
     "description": "White-top liner 35lb, 12 rolls"},
    {"supplier": "primeflex", "amount": 3420, "due_after_anchor": 5, "early_by": 7,
     "description": "Water-based flexo ink – process CMYK + PMS 186, 340 kg"},
    {"supplier": "swofreight", "amount": 2680, "due_after_anchor": 7, "early_by": 8,
     "description": "LTL freight – outbound deliveries, 2-week statement"},
    {"supplier": "primeflex", "amount": 1960, "due_after_anchor": 10, "early_by": 13,
     "description": "Overprint varnish + wash-up solution"},
]

# Calendar seasonality on order size (packaging demand dips in winter, peaks in summer/fall).
MONTH_SEASONALITY = {1: 1.0, 2: 1.0, 3: 1.0, 4: 1.0, 5: 1.0, 6: 1.02, 7: 1.02, 8: 1.0,
                     9: 1.0, 10: 1.0, 11: 1.0, 12: 1.0}
# Plant holiday shutdown: nothing ships Dec 24 – Jan 1 (orders move to Dec 23).
HOLIDAY_SHUTDOWN = ((12, 24), (1, 1))

TARGET_TODAY_BALANCE = 75000
TODAY_BALANCE_FALLBACKS = [68000]       # tried only if the story can't be met at the main target
TODAY_BALANCE_RANGE = (65000, 85000)
HISTORY_MIN_BALANCE_TARGET = 7500        # the one plausible dip near zero
OPENING_BALANCE_TARGET = 110000          # balance 12 months ago (cash has drifted down this year)
HISTORY_MIN_BALANCE_RANGE = (2000, 20000)
# Owner draws: on payroll Fridays and at month-end, cash above a ceiling goes to Daniel as a dividend.
OWNER_DRAW = {"bank": "TRANSFER TO D OKAFOR - SHAREHOLDER DIV", "reset_fraction": 0.7}
# Last resort when cash would go negative: Daniel lends the company money (penalised in calibration).
OWNER_LOAN = {"bank": "TRANSFER FROM D OKAFOR - SHAREHOLDER LOAN", "step": 10000, "floor": 1500}
# Supplier stretching: when cash is tight, movable supplier bills are paid up to N days late.
STRETCH_FLOOR = 9000
STRETCH_MAX_DAYS = 28
CALIBRATION_GRID = {"scale": [round(1.0 + 0.01 * i, 2) for i in range(81)],
                    "opening": [60000 + 20000 * i for i in range(10)],
                    "ceiling": [None, 200000, 160000, 130000]}      # None = owner takes no dividends

GAP_FIRST_NEGATIVE_WEEKS = (5, 6, 7)
GAP_DEPTH_RANGE = (-60000, -25000)       # worst week-end balance
GAP_DEPTH_TARGET = -42000
RECOVERY_WEEK_RANGE = (8, 10)            # first week back above zero (and it stays there)
SURPLUS_WEEKS = (10, 13)
SURPLUS_MIN_BALANCE = 10000              # every week 10–13 at least this
SURPLUS_END_MIN = 45000                  # week 13 at least this (spare cash to flag)
FREE_FIX_MIN_IMPROVEMENT = 5000          # moving early bills must shrink the gap by ≥ this ...
FREE_FIX_RESIDUAL_TARGET = -12000        # preferred worst balance left after free fixes
# ... but must not close it (worst balance after free fixes stays < 0).

# Tuning knobs searched by the seed (order book = confirmed future orders → draft invoices).
TUNE_GAP_LINERBOARD = list(range(14000, 38001, 2000))
TUNE_EARLY_SHIFT = [0, 7]                 # days to shift the early-scheduled bills (follow the trough)
TUNE_NEAR_BOOK = [round(0.2 + 0.1 * i, 2) for i in range(11)]     # drafts shipping in weeks 1–3
TUNE_FAR_BOOK = [round(0.6 + 0.2 * i, 2) for i in range(8)]       # drafts shipping in weeks 4–9
NEAR_BOOK_DAYS = 21
# Still-unpaid invoices (fall orders) sized at this fraction of the year's typical order;
# the seed tries 1.0 first and steps down only as far as the story needs.
TUNE_OPEN_AR = [1.0, 0.95, 0.9, 0.85, 0.8, 0.75, 0.7, 0.65, 0.6, 0.55]
# Linerboard bills received in the last weeks reflect the announced price increase.
LINERBOARD_PRICE_INCREASE = 1.08

OPEN_INVOICE_RANGE = (14, 22)

# ----------------------------------------------------------------------------- emails

EMAILS_PER_WEEKDAY = (10, 18)
EMAILS_PER_WEEKEND_DAY = (1, 4)
EMAIL_MIX = {"customer_other": 0.13, "supplier": 0.12, "noise": 0.66}   # fill-in shares
TARGET_REMITTANCES = 20
TARGET_PROMISES = 26
TARGET_DISPUTES = 10

STORY = {
    "freshmart_tone": {"days_ago": 24},
    "freshmart_cycle": {"days_ago": 4, "late_after_due": 30},   # held back: the demo trigger
    "kindred_dispute": {"days_ago": 10},
    "northern_harvest_onboarding": {"days_ago": 6, "their_terms": 75},
    "hopfield_early": {"days_ago": 2},
    "valley_thread": {"reminder": 19, "vague": 18, "followup": 12, "firm": 11},
    "mapleleaf_gmail": {"days_ago": 4},
    "ocd_remittance": {"days_ago": 1},                           # held back: next-day check
}


def gap_anchor(offset_days: int | None = None, today: date = TODAY) -> date:
    """The day the big cluster of outflows lands (moved off weekends).

    The seed records the offset it used in ACTIVE_GAP_ANCHOR so other modules agree.
    """
    offset = ACTIVE_GAP_ANCHOR["days"] if offset_days is None else offset_days
    d = today + timedelta(days=offset)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


ACTIVE_GAP_ANCHOR = {"days": GAP_ANCHOR_DAYS[0]}


# ----------------------------------------------------------------------------- seed mode
# healthy (default): a normal, profitable business with NO engineered cash gap. Problems are added
#   later as incidents (scripts/inject_incidents.py), arriving as new data the agent must notice.
# story: the original engineered week-5 cash gap with its story emails (SEED_MODE=story).
MODE = os.getenv("SEED_MODE", "healthy").strip().lower()
if MODE not in ("healthy", "story"):
    raise ValueError(f"SEED_MODE must be 'healthy' or 'story', not {MODE!r}")
OPERATING_MARGIN_TARGET = None            # story mode prefers thin margins instead
if MODE == "healthy":
    STORY_ORDERS = {}                     # no pre-planted overdue/disputed story invoices
    TARGET_TODAY_BALANCE = 160000         # a real cushion: problems hurt, but the business can fix most
    TODAY_BALANCE_FALLBACKS = []          # of them itself (chase customers, pay suppliers on time) without borrowing
    TODAY_BALANCE_RANGE = (125000, 200000)
    HISTORY_MIN_BALANCE_TARGET = 70000    # comfortable all year: no near-zero dip
    HISTORY_MIN_BALANCE_RANGE = (45000, 300000)
    OPENING_BALANCE_TARGET = 170000
    OPERATING_MARGIN_TARGET = 0.125       # cash generated before dividends, as a share of sales
    CALIBRATION_GRID = {"scale": [round(1.0 + 0.02 * i, 2) for i in range(46)],
                        "opening": [100000 + 25000 * i for i in range(9)],
                        "ceiling": [None, 320000, 260000, 220000, 190000, 170000]}

# Healthy mode: like many small firms, Northbound pays some suppliers a few days early out of habit
# (autopay, keeping good terms). Each received, unpaid, movable supplier bill is scheduled early with
# this probability; moving it back to its due date is a free fix the agent can find.
EARLY_PAY_HABIT = {"share": 0.5, "days_early": (5, 14)}
