# Healthy baseline + incident injector

The seed now builds a **normal, profitable Northbound** by default:
- about a 12% operating margin before dividends;
- about $160k in the bank;
- never below about $55k all year;
- like many small firms, it pays about half of its supplier bills a few days early out of habit.

Left alone, the forecast says *"low risk, keep watching"*. Problems are then **injected** as ordinary
new data (an email, a bill, an order), and the agent has to notice them through its normal flow:
email filter → signals → forecast → gaps → fixes.

```bash
python -m seed.seed --reset                              # healthy baseline (default; SEED_MODE=story = old engineered gap)
python scripts/verify_seed.py                            # "HEALTHY BASELINE: ALL OK" = forecast says MONITOR
python -m scripts.inject_incidents --scenario demo       # scripted: FreshMart pays late + flexo press breaks
python -m scripts.inject_incidents --random 3 --seed 7   # random mix, reproducible
python -m scripts.inject_incidents --list                # ground truth of what was injected
python -m scripts.inject_incidents --clear               # remove them (db.reset --agent-only does too)
python -m forecast.cli run                               # what the agent's forecast sees (bills, orders, accepted signals)
python -m forecast.cli run --oracle                      # DEMO ONLY: as if every injected email were read perfectly
python -m scripts.incident_sweep --runs 20               # many random mixes: can the business fix it without borrowing?
```

## The incidents

Each incident arrives **today** (the latest bank-data day), only as data a real business would get.

| Kind | What arrives | How the forecast sees it |
|---|---|---|
| `late_payment` | Email from a big or slow customer's AP: "we will pay invoice NB-… on YYYY-MM-DD" | promise signal (via the email pipeline) |
| `dispute` | Email: "we dispute invoice NB-…, amount in dispute $…" | dispute signal |
| `customer_bust` | Email: "has filed for creditor protection / entered administration" | `insolvency` signal: open invoices probably never paid, orders dropped |
| `price_hike` | Linerboard supplier email: "+X% from the 1st" | `price_change` signal: estimated purchases cost more |
| `breakdown` | Repair invoice email **and** a new $12–28k bill due in 1–2 weeks | the bill, directly |
| `rush_order` | Customer PO email, a new order (draft invoice) and a materials bill paid up front | the order and the bill, directly |
| `tax_surprise` | CRA reassessment email **and** a $9–22k bill due in 30 days | the bill, directly |
| `lost_customer` | Email: "we'll finish confirmed orders, then move to another supplier" | `customer_lost` signal: no new orders |

**Scripted scenarios** (the same every time):
- `demo`: FreshMart's biggest open invoice moves 55 days later, and a $20k press repair is due in 9
  days. The repair alone is absorbed; FreshMart's email is what tips it into a gap. Fixable without
  borrowing.
- `demo3`: a $34k repair plus an $20k CRA reassessment. The hard case, which needs the overdraft on
  top of the other fixes.

**Random mode** picks N different kinds, weighted towards the common ones, with random sizes and dates.
The same `--seed` gives the same mix.

## Rules that keep it honest

- **Incidents only enter as new data on the day they happen.** Injected emails look like any other
  email to the agent: normal message IDs, `source='seed'`, no `gt_*` columns in its inbox.
- **Ground truth lives in the `incidents` table.** It holds what was injected, every row it created
  (`affected`) and what a perfect email reader would extract (`expected_signals`). Only scoring,
  clean-up and the forecast's explicit `--oracle` flag read it; agent code never should.
  `db.get_incident_ground_truth()` sits in the scoring-only section of `app/db.py`.
- **Emails are written so a correct email pipeline can read them.** They come from the customer's
  real address and use ISO dates, plain amounts and the invoice number.
  - The `insolvency`, `customer_lost` and `price_change` signal types are new. The email extractor
    (`app/email_pipeline/models.py`) needs them added before the extractor can produce them; until then the
    demo can use `--oracle` or `--signal`.

## Results on today's healthy seed (2026-11-28)

**Baseline:** 1.4% chance of going below zero on any of the next 91 days, so MONITOR. Its lowest
point all year was about $55k.

**Scripted `demo`:**

| Step | Chance of going below zero | What it shows |
|---|---|---|
| Before | 1.4% | MONITOR |
| Repair bill arrives (the forecast sees bills directly) | 4% | Still MONITOR: the business absorbs it |
| FreshMart's email understood (oracle) | 18% | ACT, with a gap in mid-January traced to FreshMart's $47.6k invoice |
| Non-bank fixes applied (pay early bills on their due date, reminders, early-payment discounts) | 7% | Back under the 10% action threshold, with no borrowing |

**`demo3`** (the hard case): 22% from the bills alone, 61% once FreshMart's email is understood. The
non-bank fixes bring it to about 31%, and it needs about $47k of overdraft on top.

**Random sweep** (`scripts/incident_sweep.py`, 20 seeds × 3 incidents, perfect email reading
assumed). It asks whether the business can recover *without borrowing*, using every non-borrowing fix
the forecast models, applied together:

| Outcome | Count |
|---|---|
| Absorbed: stays at MONITOR | 7 |
| Needs action, recovers without borrowing (back under the 10% action threshold) | 9 |
| Needs the overdraft to get under the 10% threshold | 3 |
| Needs a bank conversation (more than the $50k limit) | 1 |

Under the stricter 5% plan target, 7 of 20 meet it without borrowing. The rest are mostly near-misses
needing a small overdraft top-up ($0.9–17k).

What decides the borrowing share is how strong the non-borrowing fixes are: calls, supplier
extensions, deposits and instalments aren't modelled yet. That's the agent's side.

These are the forecast's own estimates for a single day (option A). Nothing is played forward in
time, so this is not an outcome test.

## Known limitations

- **Every incident lands on the same day.** There is no random timing yet (that needs the
  day-by-day simulator).
- **Rush orders can be counted twice.** The materials bill for a rush order exists as a real bill,
  but the forecast doesn't know that bill belongs to that order. It may also estimate purchases for
  the order, so materials are sometimes double-counted. Shipping within 7–10 days keeps this rare
  (about 25% of futures).
- **The story emails don't exist in healthy mode.** The drip (`scripts/drip_email.py`) has nothing to
  release; `SEED_MODE=story` brings back the old engineered gap and its emails.
