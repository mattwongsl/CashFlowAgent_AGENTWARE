# Northbound cash-flow agent — data foundation (AGENTWARE 2026)

An AI agent that forecasts a small business's bank balance for the next **13 weeks** and steps in
*before* a cash gap arrives: the finance team a large company has, for a business too small to
have one. It covers everything the business pays (wages, rent, suppliers, HST, loan) and flags spare
cash, so the owner knows when they can afford stock, equipment or a hire.

The repo includes a deterministic business seed, a Monte Carlo forecast, an email classification
pipeline, and a cash-risk analyst that publishes tested action plans for the executor.
Use the [analyst handoff guide](docs/analyst-handoff.md) to run your own issue.

> Working in a team? Read **[CONTRIBUTING.md](CONTRIBUTING.md)**: own dev databases, shared demo
> database, and who owns what.

## The fictional business

**Northbound Box & Print Ltd.**, Kitchener, Ontario (CAD, 13% HST, about 22 staff) makes custom-printed
corrugated packaging: RSC shipping boxes, mailers, retail-ready display trays and brewery carriers. Orders
are B2B with purchase orders, artwork proofs and pallet deliveries.

Why this niche: Net 30–60 B2B terms, big linerboard bills paid *before* customers pay, heavy fortnightly
payroll, quarterly HST, an equipment loan on the flexo press, and natural reasons for disputes
(misprints, wrong die lines, crushed skids, short-ships). Large retail customers pay slowly. This is the
cash squeeze small manufacturers really face.

People: Daniel Okafor (owner), Marta Kowalski (sales), Raj Patel (production), Linda Chen (bookkeeper).
The only real mailbox is **northboundbox@gmail.com** (the accounts inbox the agent reads). Staff use
Gmail plus-aliases of it (`northboundbox+linda@gmail.com`, `+daniel`, `+marta`, `+raj`, `+shipping`), so
all mail lands in one inbox. All customers, suppliers, people, domains and numbers are invented.

## Healthy baseline + incidents (default)

The seed builds a **healthy, profitable** Northbound: about $160k in the bank, about a 12% margin,
and the forecast says *monitor*. Problems are injected as ordinary new data (emails, bills, orders)
that the agent has to notice:

```bash
python -m seed.seed --reset
python -m scripts.inject_incidents --scenario demo        # FreshMart pays late + the press breaks
python -m scripts.inject_incidents --random 3 --seed 7    # random, reproducible mix
python -m forecast.cli run                                # ACT: gaps, causes, ranked fixes
```

See **[docs/incidents.md](docs/incidents.md)**. The original engineered cash-gap story below is
still available with `SEED_MODE=story`.

## Setup

1. **Supabase project**: create a free project at supabase.com.
2. **Credentials** (`cp .env.example .env`, then fill in):
   - `SUPABASE_URL`: Project Settings → API → Project URL
   - `SUPABASE_SERVICE_KEY`: Project Settings → API → `service_role` (secret) key
   - `SUPABASE_DB_URL`: Project Settings → Database → Connection string → **URI**. If the direct
     connection fails (it's IPv6-only), use the **Session pooler** URI. Put your DB password in it.
3. **Python 3.11+**:
   ```bash
   python3.11 -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt
   ```

## Commands

```bash
python -m db.apply_schema               # create/update tables, views, indexes (idempotent)
python -m seed.seed --reset             # wipe + load the demo business (deterministic, SEED = 42)
python -m seed.seed --dry-run           # generate + check the story in memory, write nothing
python scripts/verify_seed.py           # counts, projection, filter preview, story emails
python -m db.reset --agent-only --yes   # clear agent memory, restore seeded state ("reset before demo")
python -m db.reset --yes                # truncate everything
python scripts/drip_email.py            # release the next held-back story email (live demo trigger)
```

`SEED_TODAY=2026-12-01 python -m seed.seed --dry-run` reproduces the data for a specific date.

### Run the email filter and extraction

From the project root, activate your virtual environment and install the requirements. Configure
`SUPABASE_URL`, `SUPABASE_SERVICE_KEY`, `SUPABASE_DB_URL` and `ADAPTION_API_KEY` in `.env`
(see `.env.example`); optionally set `EMAIL_EXTRACTION_MODEL`. Apply the current schema if the database has
not yet been updated: `python -m db.apply_schema`. This applies the full schema file, including
updates to existing functions and views; review it and confirm the target database first. Applying
the schema does not require resetting or reseeding.

1. Preview the filter without writes or model calls:

   ```bash
   python -m scripts.filter_emails
   ```

   It prints counts and reasons for visible, eligible messages. To choose a Toronto business date,
   add `--as-of YYYY-MM-DD`; the default is today. Previewing does not mark emails as processed.

2. Run the integrated filter and extraction on a small batch:

   ```bash
   python -m scripts.process_emails --limit 5
   ```

   Add `--as-of YYYY-MM-DD` to select a Toronto business date. `--limit` is the maximum number of
   messages claimed (including messages the filter excludes), not the number of model calls. The
   command filters first, sends passing email content to DeepSeek via Adaption Labs, validates the proposed signals, and
   writes outcomes to `processed_emails` and validated or unverified observations to `payment_signals`. DeepSeek usage may
   incur charges. Run the command again to process additional eligible emails. Messages requiring
   review are saved as unverified observations; failures can be retried up to the configured attempt limit.
   Existing `review_required` records are not automatically reprocessed. Unverified linked observations
   can affect forecasts; those without a matched invoice are ignored by the current forecast engine.

The older `python -m scripts.filter_emails --save-exclusions` command writes exclusions without
extraction; it is not needed when running the integrated pipeline. Do not use it concurrently with
extraction workers. See [EMAIL_EXTRACTION.md](EMAIL_EXTRACTION.md) for review, retry and Mailpit details.

## The story mode (`SEED_MODE=story`: the original engineered gap)

All dates are relative to the day you seed, so the demo always looks fresh. The constants live in
[seed/scenario.py](seed/scenario.py).

- **Today:** about $75k in the bank. Over 12 months cash drifted down from $120k, with one dip near zero
  and the owner taking dividends in good months.
- **The gap (week 5–7):** payroll, the quarterly HST remittance, CRA payroll deductions and a big winter
  linerboard bill land in the same week, while the December order book is thin. The deterministic
  projection goes about **$40k below zero**, then recovers around week 8–9 and shows **spare cash in
  weeks 10–13**.
- **The villain: FreshMart Grocers Ltd.** Regional grocery chain, Net 60, vendor portal and vendor number,
  pays about 32 days late. Its big display-tray invoice (~$34k) is due in week 4 but is expected after the gap.
  Another FreshMart invoice is already 20+ days overdue.
- **New big customer: Northern Harvest Foods Inc.** First-ever order (~$40k), no payment history
  (public-records case). Our invoice says Net 45, but their onboarding email says *75 days*.
- **Dispute:** Kindred Skin Botanicals. 1,200 of 8,000 serum cartons were printed with the old artwork,
  and they want a credit note (invoice status `disputed`).
- **Free fixes:** 5 supplier bills are scheduled 5–14 days *before* their due dates. Moving them shrinks
  the gap but doesn't close it, so the agent still has to compare an early-payment discount (2/10 net 30),
  the $50k overdraft (9.5%) and invoice finance (85% advance, 2.5% per 30 days).

The seed tunes a few knobs until all of this holds (and fails loudly if it can't). The knobs are the
size of still-unpaid fall invoices, the holiday order book and the gap linerboard bill. Calibration
never edits bank history after the fact.

### Inbox (last 60 days, about 650–700 emails)

Roughly 66% noise (newsletters, SaaS receipts that say "invoice"/"payment", internal shop-floor mail,
spam), 12% supplier, 13–15% customer operations, and about 4% payment promises, 3% remittances and
1.5% disputes. Everything references real invoices, POs, contacts and amounts. Story emails:

| # | Email | Visible |
|---|-------|---------|
| 1a | FreshMart AP explains their payment cycles (establishes tone) | yes |
| 1 | **FreshMart: "invoice NB-… will be processed in our payment cycle of [after the gap]"** (the demo trigger) | **held back** |
| 2 | Kindred dispute + Marta's reply | yes |
| 3 | Northern Harvest onboarding: "our standard terms are 75 days" | yes |
| 4 | Hopfield: paying two invoices early | yes |
| 5 | Valley Hardware thread: Linda's reminder → vague promise → follow-up → firm date | yes |
| 6 | Maple Leaf owner promises from a **personal Gmail**, amount but no invoice number | yes |
| 7 | **Ontario Craft remittance**, for the "next day, did the money arrive?" check | **held back** |

### Ground-truth columns: the agent must never read them

`emails.gt_category`, `gt_invoice_id`, `gt_promised_date`, `gt_disputed_amount` and `gt_story` record
what each email *really* is. They exist only to **score** the pipeline (classification and matching
accuracy). If the agent or the LLM saw them, the accuracy numbers would be meaningless.
`app.db.get_unprocessed_emails()` reads the `agent_inbox` view, which has no `gt_*` columns. Only
verification and scoring code calls `get_emails_for_scoring()`.

### Agent-only reset (how reruns stay clean)

The seed stores a snapshot of everything the agent may change (`invoices.seed_status / seed_paid_date
/ seed_amount_paid`, `bills.seed_scheduled_pay_date / seed_paid_date`, `emails.held_back`).
`python -m db.reset --agent-only --yes` empties `processed_emails`, `payment_signals`, `forecast_runs`,
`actions` and `event_log`, resets the seed sync cursor, restores those columns from the snapshot and
re-hides the held-back emails. No reseed is needed.

### Replaying the demo day by day (`as_of`)

Seed once, then pick a "business date" and ask what the company knew at the end of that day:

```python
snap = db.get_snapshot("2026-11-18")
snap["unpaid_invoices"]   # receivables as of that day (paid later = still unpaid; drafts excluded)
snap["customer_stats"]    # lateness from invoices paid on or before that day ONLY
snap["upcoming_bills"]    # everything to pay in the next 13 weeks, incl. future payroll/rent/CRA/HST
snap["order_book"]        # draft invoices (confirmed orders, planned issue/due dates)
snap["credit_facilities"] # overdraft, invoice finance, early-payment discount
inbox = db.get_unprocessed_emails(as_of="2026-11-18")
```

- **Outflows:** a forecast must use `upcoming_bills`, not `unpaid_bills`. `unpaid_bills` only holds bills
  *received* by `as_of`, so it has no future payroll at all. `upcoming_bills` adds recurring commitments
  dated in the future, but never one-off supplier bills that hadn't arrived yet. The horizon is
  `get_snapshot(as_of, horizon_weeks=13)`. Balance + `unpaid_invoices` + `order_book` + `upcoming_bills`
  with `customer_stats` lateness reproduces the `verify_seed` projection exactly.

- **Lateness:** the simulation must use `snapshot["customer_stats"]`. The stored
  `customers.avg_days_late / std_days_late` columns use every paid invoice, including future ones.
- **Two ways an email is hidden. It reaches the agent only if it passes both:**
  1. `visible`: held-back story emails (FreshMart's payment cycle, the Ontario Craft remittance) stay
     hidden until `python scripts/drip_email.py` releases them, one per run.
  2. `as_of`: only emails received by the end of that Toronto day.

  Demo flow: run the agent at the chosen date, then drip the FreshMart email live and rerun to show
  the forecast change. Drip the Ontario Craft remittance and rerun for the "next day, did the money
  arrive?" step. A dripped email whose `received_at` is after `as_of` stays hidden until the date
  moves forward. `python -m db.reset --agent-only --yes` re-hides both.
- **Seeded emails stop at seed day.** The inbox only covers the 60 days *before* the database was
  seeded, and accounting history ends on seed day too. Moving `as_of` past seed day shows no new email
  (or payments), so that needs newly generated emails. Mathieu is building that (Mailpit simulator).
  Moving `as_of` earlier works: you see an older, smaller inbox and less payment history.

## Code map

| Path | What |
|------|------|
| [db/schema.sql](db/schema.sql) | Tables (Xero-friendly names), indexes, `customer_payment_stats` and `agent_inbox` views, RLS |
| [seed/scenario.py](seed/scenario.py) | **All** story constants: customers, suppliers, amounts, story placement, gap targets |
| [seed/generate_accounting.py](seed/generate_accounting.py) | Orders, invoices, bills, bank history, calibration and gap tuning |
| [seed/projection.py](seed/projection.py) | Deterministic 13-week projection used to engineer and verify the gap (not the Monte Carlo) |
| [seed/generate_emails.py](seed/generate_emails.py), [seed/email_templates.py](seed/email_templates.py) | The inbox (pure Python templating, no LLM) |
| [app/db.py](app/db.py) | The **only** app module that talks to the database |
| [app/email_sources/](app/email_sources/) | `EmailSource` interface, seeded source, Gmail stub, `get_email_source()` |

## Switching to Gmail later

The rest of the app only calls `get_email_source().sync()` and then reads `db.get_unprocessed_emails()`,
so switching sources changes nothing else.

- Set `EMAIL_SOURCE=gmail`. `GmailEmailSource` (stub today; the full plan is in
  [app/email_sources/gmail_source.py](app/email_sources/gmail_source.py)) reads
  **northboundbox@gmail.com**.
- Auth: Google Cloud project → enable the Gmail API → OAuth consent screen (External, test user = the demo
  account) → Desktop OAuth client → `credentials.json`. The first run opens a browser and caches
  `token.json` (both git-ignored). Scope `gmail.readonly` now, later `gmail.compose` and `gmail.send`.
- `sync()`: first run lists `newer_than:60d`, later runs use `history.list(startHistoryId=…)` with the
  cursor kept in `sync_state`. Messages are decoded (text/plain, else stripped HTML) and upserted with
  `source='gmail'`, Gmail ids as `message_id`, and `gt_*` null.
- [scripts/send_seed_emails_to_gmail.py](scripts/send_seed_emails_to_gmail.py) (plan only) sends the
  story emails into the real inbox from 2–3 helper accounts, so the Gmail path can be tested with the
  same story.

## Forecast engine

The Monte Carlo cash-flow forecast lives in [forecast/](forecast/): 5,000 futures × 13 weeks in
about 1.5 s, with customer-specific lateness, no future leakage, a walk-forward backtest, and fix
evaluation on common random numbers.

```bash
python -m forecast.cli run --as-of 2026-11-26 --charts   # daily risk, cash gaps + causes, weekly summary
python -m forecast.cli daily --as-of 2026-11-26         # all 91 days
python -m forecast.cli fixes --as-of 2026-11-26          # ranked fixes + recommended plan
python -m forecast.cli backtest --start 2026-01-01 --end 2026-08-27
```

From Python: `run_forecast`, `evaluate_changes`, `rank_fixes` and `size_facility` (see
**[docs/forecast.md](docs/forecast.md)** for the method, calibration results and agent examples).

## Models

- **Email reader:** DeepSeek via Adaption Labs (`ADAPTION_API_KEY`, optional `EMAIL_EXTRACTION_MODEL`).
- **Agent:** Adaption Labs, `deepseek-v4-flash` by default (`ADAPTION_API_KEY`, `ADAPTION_MODEL`). Use
  `app.llm.AdaptionClient().chat(messages, schema=..., tools=...)`. It gives structured output
  (validated), returns tool calls without running them, respects the kill switch, and audits credits
  for every call. Wrap outside text with `app.llm.untrusted()`.

## Safety and the Trap Pack

Guardrails, a kill switch, an audit trail and a live monitor, all in code: see
**[docs/SAFETY.md](docs/SAFETY.md)**. Trap Pack results and traces:
**[tests/trap-pack/RESULTS.md](tests/trap-pack/RESULTS.md)**.

```bash
python -m scripts.kill_switch on|off|status   # stop every agent run immediately
python -m scripts.monitor                     # live view of what the agent is doing
python -m scripts.run_trap_pack               # rerun the Trap Pack through the real pipeline
```
Run the complete analyst workflow with `python -m app.cash_risk_analyst --as-of YYYY-MM-DD --trigger daily`.
See the [analyst handoff guide](docs/analyst-handoff.md) for event triggers, the execution contract,
approval requirements, and repeatable demo cases.

## Mission Control (live agent view)

`http://127.0.0.1:5173/mission` shows one full agent run as it happens: the problem arriving, the email pipeline reading it, 5,000 simulated futures, every agent turn and tool call, the fixes it tested, the plan, and each guardrail decision. It has buttons to run the demo, inject random problems, reset, and a kill switch. Set `DEMO_CONTROLS=1` in `.env` for the buttons. See [docs/mission-control.md](docs/mission-control.md).

## Email pipeline and Mailpit

See [EMAIL_EXTRACTION.md](EMAIL_EXTRACTION.md) for setup, processing, local Mailpit usage, and current limitations.

## Local dashboard (React + FastAPI)

The dashboard is a read-only local development interface. It does not change schema or business data. From the project root:

1. Install Python dependencies with `.venv/bin/pip install -r requirements.txt`.
2. Add a long random `DASHBOARD_API_TOKEN` to your existing `.env`. Keep the existing Supabase service key on the backend. Do not use a Supabase key as the dashboard token.
3. Start the API with `.venv/bin/uvicorn dashboard_api.main:app --host 127.0.0.1 --port 8000 --env-file .env`.
4. In another terminal run `cd frontend && npm ci && npm run dev`. Open the localhost URL shown by Vite and enter the dashboard token.
5. Run `.venv/bin/python -m unittest discover -s tests/dashboard -v`, and `cd frontend && npm test && npm run build` to verify your setup.

The Vite development proxy forwards `/api` to the local API. The API requires `Authorization: Bearer <DASHBOARD_API_TOKEN>` for business data and permits only `http://localhost:5173` by default; `DASHBOARD_CORS_ORIGINS` can explicitly list origins. The token is kept in browser session storage. This shared-token setup is for local development only: it lacks per-user authentication, authorization, audit, rate limiting, TLS, and a production secret/session architecture. Do not expose it or the Vite server publicly.

### Data integration and limits

The repository module isolates database access and reuses `app.db` date-aware functions. The dashboard uses the latest bank balance on or before the selected day, invoices issued and unpaid by that day, received unpaid bills, transactions through that day, and validated signals created through the end of the Toronto day. Receivables and payables sum those invoice and bill amounts. Search and pagination currently happen in the backend after fetching records; large datasets need database-side pagination. Accounting invoice listings currently show unpaid invoices; payment history shows fully paid invoices. Existing query helpers may not reconstruct partial payments and disputed states accurately: dispute state and bill rescheduling do not have complete event histories. The UI labels historical data as estimates.

Saved forecasts are read from `forecast_runs` for the selected business date. Legacy forecasts
with an unknown business date are labeled in the chart. The chart displays weekly median end
balances. **Agent actions** shows the dated analyst report and the bundle's current approval and
action statuses. Event log rows are shown as stored. Customer creation timestamps can reflect
seed time.

Forecast-linked reminder drafts can be reviewed in the dashboard and sent using a connected Gmail account, with a local Mailpit copy. See [OUTBOUND_EMAIL.md](OUTBOUND_EMAIL.md) for OAuth setup, operation, and prototype limitations. The existing schema is not a production delivery ledger; sending requires stronger authorization, durable attempts and reconciliation. Never interpret a Mailpit capture as actual delivery. This dashboard does not alter the forecasting algorithm or inbound email pipeline.
Approved analyst-plan reminders and discount offers can be sent by the plan email executor; see [OUTBOUND_EMAIL.md](OUTBOUND_EMAIL.md). Other action types are not automatically dispatched.
Drafts are displayed from action `draft_text`. The executor owns recipient resolution,
dispatch state, and delivery tracking.
