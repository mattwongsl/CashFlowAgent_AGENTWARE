"""Inject problems into the healthy Northbound business, as new data arriving today.

    python -m scripts.inject_incidents --scenario demo            # scripted: FreshMart pays late + press breaks
    python -m scripts.inject_incidents --scenario demo3           # ... + CRA reassessment
    python -m scripts.inject_incidents --random 3 --seed 7        # random mix, reproducible by seed
    python -m scripts.inject_incidents --kind dispute --kind rush_order
    python -m scripts.inject_incidents --list                     # what's been injected (ground truth)
    python -m scripts.inject_incidents --clear                    # remove all injected incidents
    add --dry-run to preview without writing

Incidents arrive only as ordinary data (emails, bills, orders). The agent is never told; ground truth
goes to the `incidents` table (scoring / demo oracle only). `python -m db.reset --agent-only --yes`
also removes them.
"""
from __future__ import annotations

import argparse
import json

from seed import incidents as I


def signal_args(inc: I.Incident) -> list[str]:
    """The forecast CLI --signal strings a perfect email reader would produce (demo shortcut)."""
    out = []
    for s in inc.expected_signals:
        t = s["type"]
        if t == "promise":
            out.append(f"promise:{s['invoice_number']}:{s['promised_date']}")
        elif t == "dispute":
            out.append(f"dispute:{s['invoice_number']}:{s['disputed_amount']}")
        elif t in ("insolvency", "customer_lost"):
            out.append(f"{'insolvency' if t == 'insolvency' else 'lost'}:{s['customer_id']}")
        elif t == "price_change":
            out.append(f"price:{s['category']}:{s['pct']}:{s['effective_date']}")
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario", choices=sorted(I.SCENARIOS))
    ap.add_argument("--random", type=int, default=None, metavar="N")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--kind", action="append", default=[], choices=sorted(I.BUILDERS))
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--clear", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    from db.connection import get_connection
    if a.clear:
        from db.reset import remove_incidents
        with get_connection() as conn:
            print(f"removed {remove_incidents(conn)} incident(s) and every row they created")
        return
    if a.list:
        with get_connection() as conn:
            rows = conn.execute("select id, as_of, mode, seed, severity, title, notes from incidents order by id").fetchall()
        for r in rows:
            print(f"{r[0]:<34} {r[1]}  {r[2]:<8} seed={r[3]}  {r[4]:<8}  {r[5]}\n{'':36}{r[6]}")
        print(f"{len(rows)} incident(s)")
        return
    if a.scenario:
        incs = I.inject(I.SCENARIOS[a.scenario], mode="scripted", seed=a.seed, dry_run=a.dry_run)
    elif a.random:
        incs = I.inject_random(a.random, a.seed, dry_run=a.dry_run)
    elif a.kind:
        incs = I.inject([(k, {}) for k in a.kind], mode="scripted", seed=a.seed, dry_run=a.dry_run)
    else:
        ap.error("choose --scenario, --random N, --kind, --list or --clear")
    for inc in incs:
        print(f"{'[dry run] ' if a.dry_run else ''}{inc.id}  ({inc.severity})  {inc.title}\n    {inc.summary}")
    sig = [s for inc in incs for s in signal_args(inc)]
    if sig:
        print("\nThe agent should pick these up from the inbox. Demo shortcut if the email pipeline isn't run:")
        print("  python -m forecast.cli run --oracle        (reads the ground truth; never use it in the agent)")
        print("  or: python -m forecast.cli run " + " ".join(f"--signal {x}" for x in sig))
    if a.dry_run:
        print("\n(dry run: nothing written)")


if __name__ == "__main__":
    main()
