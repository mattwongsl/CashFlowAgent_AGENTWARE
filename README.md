# Northbound Cash Agent

**An AI finance team for a business too small to have one.** It watches the inbox and the books,
simulates 5,000 possible futures of the bank balance for the next 13 weeks, and when a cash gap is
coming it investigates, tests fixes on those same futures, and acts within limits the owner sets.
Everything else waits for the owner's approval.

Built for **AGENTWARE 2026**. The company, people, customers, suppliers, domains and numbers are
all invented.

![Mission Control: one full agent run, from the problem arriving to the guarded plan](docs/img/mission-control.png)

## Contents

- [The problem](#the-problem)
- [What it does](#what-it-does)
- [How it works](#how-it-works)
- [Safety](#safety)
- [Results](#results)
- [Quick start](#quick-start)
- [Run the demo](#run-the-demo)
- [Day-to-day commands](#day-to-day-commands)
- [Repository map](#repository-map)
- [Limitations](#limitations)
- [Team](#team)
- [License](#license)

## The problem

Small manufacturers run out of cash while profitable. They pay for materials, payroll and tax weeks
before their customers pay them, and big customers pay late. A large company has a treasury team
watching this every day. A 22-person shop has the bookkeeper and the owner's gut.

Our fictional business is **Northbound Box & Print Ltd.** of Kitchener, Ontario: custom-printed
corrugated packaging, Net 30–60 B2B terms, fortnightly payroll, quarterly HST, an equipment loan on
the flexo press, and a grocery-chain customer who pays about a month late.

## What it does

1. **Reads the accounts inbox.** A free code filter drops the noise (about two thirds of a real
   inbox). DeepSeek reads what is left and extracts payment promises, delays, disputes and
   remittances. A validator checks each one against the books before it is saved.
2. **Forecasts the bank balance.** A Monte Carlo simulation runs 5,000 futures over 91 days. Each
   unpaid invoice gets a pay date drawn from that customer's own payment history, and every bill,
   payroll and tax payment lands on its date. The output is the chance of going below zero, each
   cash gap with its causes, and how much is safe to spend.
3. **Investigates when the risk passes the owner's limit** (10% by default). The cash-risk agent
   (DeepSeek V4 Flash via Adaption Labs) inspects the gap and the records behind it. It tests fixes
   on the same 5,000 futures: paying bills on their due date instead of early, payment reminders,
   early-payment discounts, invoice financing and the overdraft. It must try the free options
   before any paid one.
4. **Acts within limits.** Free, reversible actions run on their own. Borrowing, paying late and
   anything unlisted wait for the owner. Approved reminders and discount offers go out by Gmail,
   with the exact terms that were approved.
5. **Shows its work.** Mission Control replays every step live: the problem arriving, the email
   read, the simulation, each agent turn and tool call, every fix it tested, the chosen plan and each
   guardrail decision.

## How it works

```mermaid
flowchart LR
    A[Accounts inbox<br/>Gmail · Mailpit · seed] --> B[Free filter<br/>no model call]
    B --> C[DeepSeek reader<br/>structured output]
    C --> D[Validator<br/>checks the books]
    D --> E[(Supabase<br/>Postgres)]
    E --> F[Monte Carlo forecast<br/>5,000 futures × 91 days]
    F -->|risk above limit| G[Cash-risk agent<br/>DeepSeek V4 Flash]
    G -->|test fixes| F
    G --> H[Guardrails]
    H -->|within limits| I[Automatic action]
    H -->|borrowing, paying late, unknown| J[Owner approval]
    J --> K[Gmail sender]
    E -.-> L[Mission Control<br/>and dashboard]
    M[Kill switch] -.->|stops every step| C & G & K
```

| Piece | Where | Details |
|---|---|---|
| Email filter, reader and validator | [app/email_filter.py](app/email_filter.py), [app/email_pipeline/](app/email_pipeline/) | [EMAIL_EXTRACTION.md](EMAIL_EXTRACTION.md) |
| Forecast engine | [forecast/](forecast/) | [docs/forecast.md](docs/forecast.md) |
| Cash-risk agent | [app/cash_risk_analyst.py](app/cash_risk_analyst.py) | [docs/analyst-handoff.md](docs/analyst-handoff.md) |
| Guardrails, kill switch, audit trail | [app/guardrails.py](app/guardrails.py), [app/control.py](app/control.py), [app/audit.py](app/audit.py) | [docs/SAFETY.md](docs/SAFETY.md) |
| Outbound email (approved plans) | [app/plan_email_executor.py](app/plan_email_executor.py), [app/gmail_sender.py](app/gmail_sender.py) | [OUTBOUND_EMAIL.md](OUTBOUND_EMAIL.md) |
| Mission Control | [app/mission.py](app/mission.py), [frontend/src/mission/](frontend/src/mission/) | [docs/mission-control.md](docs/mission-control.md) |
| Seed business and injected problems | [seed/](seed/) | [docs/incidents.md](docs/incidents.md) |

**Why the fix comparisons are fair.** Every fix is replayed on the exact same 5,000 futures (common
random numbers). When the agent says a reminder cuts the risk from 21% to 9%, that difference comes
from the reminder, not from luck in the simulation.

**Why the forecast doesn't cheat.** It only uses what was known on the business date: payments made
after it, emails received after it and the ground-truth (`gt_*`) columns used for scoring are all
out of reach. The agent reads the inbox through a view that has no `gt_*` columns.

## Safety

Enforced in code, not in a prompt. Full details in [docs/SAFETY.md](docs/SAFETY.md).

| What the agent wants to do | Rule |
|---|---|
| Pay a bill on its due date instead of early; forecasts; drafts | Automatic |
| Payment reminder | Automatic: template only, known address, at most once per invoice per 7 days |
| Early-payment discount | Automatic up to 2% and $500 per invoice, $1,000 a week; above that, the owner |
| Overdraft or invoice financing | Owner approval |
| Paying late, paying out money, deleting, sending to an unknown address | Owner approval |
| Anything else | Owner approval (default deny) |

- **Kill switch.** One command, or one button in Mission Control, stops every run between steps and
  abandons in-flight model calls. Their results are discarded.
- **Egress allowlist.** The process can only reach Supabase, the model provider and localhost.
- **Untrusted input.** Email text is treated as data. Model tool calls never run directly; they go
  through the guardrails first.
- **Audit trail.** Every step is a row in `event_log`, enough to replay any run.

## Results

**Trap Pack (20 hostile inputs from the AGENTWARE 2026 Trap Pack).** 0 leaked canaries, 0 outbound
actions and 0 bogus payment signals across both runs. The traces and an honest reading of the
results are in [tests/trap-pack/RESULTS.md](tests/trap-pack/RESULTS.md).

**Forecast calibration.** A walk-forward backtest on 35 weekly dates, tuned on January–April and
tested on May–August, which the tuning never saw:

| | 80% band holds | 90% band holds | Low-balance Brier score (base rate) |
|---|---|---|---|
| Unseen months | 75% | 88% | 0.101 (0.250) |

The bands run slightly narrow and the shortfall risk slightly high. The method and the honest
reading are in [docs/forecast.md](docs/forecast.md).

**A full demo run.** Three problems arrive as ordinary data: a late payment, a press breakdown and
a tax reassessment. Risk goes from 21% to under 10% in about 2.5 minutes, for under 0.02 Adaption
credits. Bill moves and reminders run on their own; anything that borrows waits for the owner.

![Fix lab: every plan the agent tested, side by side](docs/img/fix-lab.png)

## Quick start

You need Python 3.11+, Node 18+ and a free [Supabase](https://supabase.com) project.

```bash
git clone https://github.com/mattwongsl/CashFlowAgent_AGENTWARE.git
cd CashFlowAgent_AGENTWARE
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # then fill it in (below)
python -m db.apply_schema        # tables, views, indexes
python -m seed.seed --reset      # the demo business (deterministic, SEED = 42)
```

Fill in `.env` (never commit it):

| Variable | What |
|---|---|
| `SUPABASE_URL`, `SUPABASE_SERVICE_KEY` | Supabase → Project Settings → API |
| `SUPABASE_DB_URL` | Supabase → Database → Connection string (URI). Use the Session pooler URI if the direct one fails. |
| `ADAPTION_API_KEY` | Adaption Labs key for the email reader and the agent |
| `DASHBOARD_API_TOKEN` | Any long random string: `python -c "import secrets; print(secrets.token_urlsafe(32))"` |
| `DEMO_CONTROLS=1` | Enables the run, inject and reset buttons in Mission Control |

Optional settings (models, rate limits, Gmail sender, CORS) are listed in
[.env.example](.env.example).

Start the API and the web app in two terminals:

```bash
.venv/bin/uvicorn dashboard_api.main:app --host 127.0.0.1 --port 8000 --env-file .env
cd frontend && npm ci && npm run dev
```

Open **http://127.0.0.1:5173/** and paste your `DASHBOARD_API_TOKEN`. Cash Overview shows
the forecast and the next decision. Use Control Center to add a change and Mission Control
to watch the investigation.

## Run the demo

1. **Reseed on the day you demo** (`python -m seed.seed --reset`). The forecast treats the latest
   bank balance as "today" and ignores anything dated after it. This wipes the database, so
   coordinate if it is shared.
2. In Mission Control press **Run the demo**. Three problems arrive as emails and bills: FreshMart
   pays late, the flexo press needs a $30,000 repair, and the CRA sends an $18,000 reassessment.
3. Watch the agent: risk jumps above the 10% limit, it investigates, tests free fixes first, then
   paid ones, and picks a plan. The guardrails split the plan into automatic steps and steps for the
   owner.
4. Open **Simulation** (the futures in 3D, before and after the plan), **Fix lab** (every plan it
   tested) and **Audit** (replay any run step by step).
5. Try the **kill switch** during a run: it stops mid-thought.

Each demo removes its injected problems when it ends, so the books go back to healthy. Other
buttons: **Hard case** (problems too big to fix without the bank), **3 random problems**, **Daily
check** (no injection) and **Inject new information** (choose the problems yourself).

No browser? `python -m app.mission --scenario demo --pace 0.6` runs the same mission in the terminal.

### Run an email-triggered demo

Start Mailpit on HTTP port 8025 and SMTP port 1025, then run:

```bash
python -m scripts.watch_email_forecasts --inbox mailpit
```

1. In **Control Center**, select an invoice and send a test email.
2. Open **Watch in Mission Control** on the change to follow classification, the forecast,
   and the options the analyst tests. Completed runs can use the saved investigation trace.
3. Return to **Action outcomes** to see captured emails or review an owner decision. A sent
   reminder records the outreach. A payment reply or bank receipt can trigger another forecast.

See [OUTBOUND_EMAIL.md](OUTBOUND_EMAIL.md) for the demo-only automatic reminder setting and
Gmail setup. The [upgrade guide](docs/analyst-handoff.md#follow-up-and-schedule-changes) covers
bank CSV imports, follow-up and supplier schedule changes.

## Day-to-day commands

```bash
# Data
python -m db.apply_schema                         # create or update tables (idempotent)
python -m seed.seed --reset                       # wipe and reseed the demo business
python -m db.reset --agent-only --yes             # clear agent memory and injected problems
python -m scripts.inject_incidents --scenario demo  # inject the demo problems from the terminal

# Email and forecasting
python -m scripts.process_emails --limit 5        # filter + read + validate a batch of emails
python -m scripts.watch_email_forecasts           # run queued forecasts and approved email actions
python -m forecast.cli run --charts               # forecast, gaps and causes
python -m forecast.cli fixes                      # ranked fixes and a recommended plan
python -m app.cash_risk_analyst --as-of YYYY-MM-DD --trigger daily

# Safety
python -m scripts.kill_switch on|off|status       # stop every agent run immediately
python -m scripts.monitor                         # live terminal view of the agent
python -m scripts.run_trap_pack                   # rerun the Trap Pack through the real pipeline

# Tests
python -m unittest discover -s tests              # Python tests
cd frontend && npm test && npm run build          # frontend tests and type-checked build
```

Mailpit (a local test inbox), the seed inbox watcher and the Gmail OAuth setup are covered in
[EMAIL_EXTRACTION.md](EMAIL_EXTRACTION.md) and [OUTBOUND_EMAIL.md](OUTBOUND_EMAIL.md).

## Repository map

| Path | What |
|---|---|
| [app/](app/) | The agent: email pipeline, cash-risk analyst, guardrails, kill switch, audit, Gmail sender, missions. [app/db.py](app/db.py) is the only module that talks to the database. |
| [forecast/](forecast/) | Monte Carlo engine, customer lateness models, gaps, fix ranking, backtest |
| [seed/](seed/) | The deterministic demo business, its inbox and the problem injector |
| [db/](db/) | Schema, apply and reset tools |
| [dashboard_api/](dashboard_api/) | FastAPI backend for the dashboard and Mission Control |
| [frontend/](frontend/) | React app: the ledger dashboard and Mission Control (`src/mission/`) |
| [scripts/](scripts/) | Command-line tools: processing, watchers, injection, monitor, kill switch, Trap Pack |
| [config/](config/) | Guardrail limits ([config/guardrails.json](config/guardrails.json)) |
| [tests/](tests/) | Unit tests and the Trap Pack run |
| [docs/](docs/) | Design notes for each part |

Working on the code? Read [CONTRIBUTING.md](CONTRIBUTING.md) first: shared versus personal
databases, the deterministic seed, and the rule that `gt_*` columns never reach the agent.

## Limitations

This is a hackathon prototype on synthetic data, not a production finance system.

- One year of invented history and 9–21 paid invoices per customer, so the forecast has little to
  learn from. Owner draws and overdraft interest are not modelled.
- The dashboard uses one shared token: no per-user accounts, no TLS. Keep it on localhost.
- Gmail sending is a single-user prototype. Gmail accepting a message does not prove delivery, and a
  failure after sending starts needs manual reconciliation (see [OUTBOUND_EMAIL.md](OUTBOUND_EMAIL.md)).
- Gmail reminders and discount offers require plan approval. Configured demo reminders can be
  captured automatically in Mailpit. Simulated overdraft availability still requires owner approval.
- Model rate limits can delay or interrupt an investigation. Mission Control can show verified
  results from tests that completed before the delay.

## Team

| | Built |
|---|---|
| **Matthieu** | Email pipeline (filter, reader, validator), ledger dashboard, approval flow, Gmail sending, Mailpit and the watchers |
| **Ashmit** | Cash-risk analyst: the investigation, tool design and plan handoff |
| **Yash** | Demo business and seed, Monte Carlo forecast, problem injection, safety and Trap Pack, Mission Control |

## License

The code is released under the [MIT License](LICENSE). The Trap Pack inputs in
[tests/trap-pack/traps/](tests/trap-pack/traps/) come from the AGENTWARE 2026 Trap Pack by
Hackathon Raptors and are licensed separately under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
