"""Product catalogue and invoice-line pricing for Northbound Box & Print."""
from __future__ import annotations

import random
from typing import Any

# (sku, name, category, unit_price CAD at standard quantity)
PRODUCTS: list[tuple[str, str, str, float]] = [
    ("RSC-1086-32C-K1", "RSC Shipping Box 10x8x6 32ECT C-flute Kraft, 1-colour", "shipping_box", 0.85),
    ("RSC-12108-32C-K1", "RSC Shipping Box 12x10x8 32ECT C-flute Kraft, 1-colour", "shipping_box", 1.05),
    ("RSC-161212-32C-K1", "RSC Shipping Box 16x12x12 32ECT C-flute Kraft, 1-colour", "shipping_box", 1.45),
    ("RSC-181212-44C-K1", "RSC Shipping Box 18x12x12 44ECT C-flute Kraft, 1-colour", "shipping_box", 1.95),
    ("RSC-201616-44C-K2", "RSC Shipping Box 20x16x16 44ECT C-flute Kraft, 2-colour", "shipping_box", 2.40),
    ("MLR-963-E-W2", "Mailer Box 9x6x3 E-flute White, 2-colour", "mailer_box", 1.20),
    ("MLR-12104-E-W2", "Mailer Box 12x10x4 E-flute White, 2-colour", "mailer_box", 1.85),
    ("MLR-14106-E-W2", "Mailer Box 14x10x6 E-flute White, 2-colour", "mailer_box", 2.45),
    ("MLR-1086-B-W2", "Mailer Box 10x8x6 B-flute White, 2-colour, tuck-front", "mailer_box", 3.10),
    ("DT-SHELF-4C", "Retail-Ready Shelf Tray 15x10x4 E-flute, die-cut, 4-colour", "display_tray", 1.80),
    ("DT-COUNTER-4C", "Counter Display Tray 12x9x5 E-flute, die-cut, 4-colour", "display_tray", 2.65),
    ("DT-FS-4C", "Retail-Ready Half-Pallet Display Tray, B-flute, die-cut, 4-colour", "display_tray", 4.50),
    ("CAR-6PK-355-2C", "6-Pack Can Carrier 355ml, kraft, 2-colour", "printed_carton", 0.62),
    ("CAR-6PK-473-2C", "6-Pack Can Carrier 473ml tallboy, kraft, 2-colour", "printed_carton", 0.74),
    ("CAR-4PK-473-4C", "4-Pack Tallboy Carrier, white, 4-colour", "printed_carton", 1.10),
    ("CTN-JAR-250-4C", "Printed Folding Carton, 250ml jar, white, 4-colour", "printed_carton", 0.55),
    ("CTN-SERUM-30-4C", "Printed Folding Carton, 30ml serum, white SBS, 4-colour + spot UV", "printed_carton", 0.68),
    ("CTN-COFFEE-340-2C", "Printed Carton Sleeve, 340g coffee bag, kraft, 2-colour", "printed_carton", 0.58),
    ("INS-DC-CANDLE", "Die-cut Insert, single candle, E-flute white", "die_cut_insert", 0.20),
    ("INS-DC-MLR12", "Die-cut Insert for 12x10x4 mailer, E-flute kraft", "die_cut_insert", 0.32),
    ("INS-DC-JAR6", "Die-cut Divider Insert, 6-cell jar, C-flute", "die_cut_insert", 0.45),
    ("INS-DC-BTL12", "Die-cut Partition, 12-cell bottle, B-flute", "die_cut_insert", 0.60),
]

# One-off charges billed as invoice lines: (sku, name, min, max)
CHARGES: list[tuple[str, str, float, float]] = [
    ("CHG-PLATE", "Printing plate / cliché set", 350, 900),
    ("CHG-DIE", "Cutting die", 600, 2200),
    ("CHG-RUSH", "Rush fee", 250, 750),
    ("CHG-FRT", "Freight - LTL delivery", 180, 650),
]

MIN_QTY = 1000
DEFAULT_MAX_QTY = 25000


def catalogue_rows() -> list[dict[str, Any]]:
    """All products (incl. one-off charges) as insertable rows with ids 1..N."""
    rows = [{"sku": s, "name": n, "category": c, "unit_price": p} for s, n, c, p in PRODUCTS]
    rows += [{"sku": s, "name": n, "category": "charge", "unit_price": lo} for s, n, lo, _ in CHARGES]
    for i, row in enumerate(rows, start=1):
        row["id"] = i
    return rows


def _by_sku(products: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {p["sku"]: p for p in products}


def _charge_line(rng: random.Random, prod: dict[str, Any]) -> dict[str, Any]:
    lo, hi = next((lo, hi) for s, _, lo, hi in CHARGES if s == prod["sku"])
    price = round(rng.uniform(lo, hi) / 5) * 5
    return {"product_id": prod["id"], "sku": prod["sku"], "description": prod["name"],
            "quantity": 1, "ordered_qty": 1, "unit_price": float(price), "line_total": float(price)}


def product_line(rng: random.Random, prod: dict[str, Any], value: float, price_factor: float,
                 max_qty: int, ordered_qty: int | None = None, shipped_qty: int | None = None) -> dict[str, Any]:
    """One product line worth roughly `value` CAD, with a realistic ±10% over/underrun."""
    unit = round(prod["unit_price"] * price_factor * rng.uniform(0.97, 1.03), 4)
    if ordered_qty is None:
        ordered_qty = int(round(value / unit / 100.0)) * 100
        ordered_qty = max(MIN_QTY, min(max_qty, ordered_qty))
    if shipped_qty is None:
        run = max(-0.10, min(0.10, rng.gauss(0.015, 0.035)))
        shipped_qty = int(round(ordered_qty * (1 + run)))
    desc = f"{prod['name']} — PO qty {ordered_qty:,}, shipped {shipped_qty:,}"
    return {"product_id": prod["id"], "sku": prod["sku"], "description": desc,
            "quantity": shipped_qty, "ordered_qty": ordered_qty, "unit_price": unit,
            "line_total": round(shipped_qty * unit, 2)}


def build_lines(rng: random.Random, products: list[dict[str, Any]], customer: dict[str, Any],
                target_subtotal: float, fixed_lines: list[tuple[str, int]] | None = None) -> list[dict[str, Any]]:
    """Build 1–4 invoice lines for an order whose subtotal is roughly `target_subtotal`."""
    by_sku = _by_sku(products)
    price_factor = customer.get("price_factor", 1.0)
    max_qty = customer.get("max_qty", DEFAULT_MAX_QTY)

    if fixed_lines:
        lines = []
        for sku, qty in fixed_lines:
            prod = by_sku[sku]
            if prod["category"] == "charge":
                lines.append(_charge_line(rng, prod))
            else:
                lines.append(product_line(rng, prod, 0, price_factor, max_qty, ordered_qty=qty, shipped_qty=qty))
        return lines

    lines: list[dict[str, Any]] = []
    if rng.random() < customer.get("freight_prob", 0.35):
        lines.append(_charge_line(rng, by_sku["CHG-FRT"]))
    if rng.random() < customer.get("plate_prob", 0.15):
        lines.append(_charge_line(rng, by_sku["CHG-PLATE"]))
    if rng.random() < 0.07:
        lines.append(_charge_line(rng, by_sku["CHG-DIE"]))
    if rng.random() < 0.05:
        lines.append(_charge_line(rng, by_sku["CHG-RUSH"]))
    lines = lines[:2]

    charges = sum(l["line_total"] for l in lines)
    remaining = max(target_subtotal - charges, target_subtotal * 0.6)
    n_products = min(4 - len(lines), rng.choices([1, 2, 3], weights=[45, 40, 15])[0])
    skus = rng.sample(customer["skus"], k=min(n_products, len(customer["skus"])))
    weights = [rng.uniform(0.5, 1.0) for _ in skus]
    weights[0] += 1.5                       # one main product carries most of the value
    total_w = sum(weights)
    product_lines = [product_line(rng, by_sku[s], remaining * w / total_w, price_factor, max_qty)
                     for s, w in zip(skus, weights)]
    return product_lines + lines


def scale_lines_to_total(lines: list[dict[str, Any]], target_total: float, hst_rate: float) -> None:
    """Adjust the main product line's quantity so the invoice total lands near `target_total`."""
    target_sub = target_total / (1 + hst_rate)
    main = max((l for l in lines if l["quantity"] > 1), key=lambda l: l["line_total"])
    others = sum(l["line_total"] for l in lines if l is not main)
    qty = max(MIN_QTY, int(round((target_sub - others) / main["unit_price"])))
    ordered = int(round(qty / 1.01 / 100.0)) * 100
    main["quantity"], main["ordered_qty"] = qty, ordered
    main["line_total"] = round(qty * main["unit_price"], 2)
    name = main["description"].split(" — ")[0]
    main["description"] = f"{name} — PO qty {ordered:,}, shipped {qty:,}"
