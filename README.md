# Northbound Cash Agent

**An AI finance team for a business too small to have one.** It watches the inbox and the books,
simulates 5,000 possible futures of the bank balance for the next 13 weeks, and when a cash gap is
coming it investigates, tests fixes on those same futures, and acts within limits the owner sets.
Everything else waits for the owner's approval.

Built for **AGENTWARE 2026**. The company, people, customers, suppliers, domains and numbers are
all invented.

**Judges:** [Read the demo video trace](traces/demo-video-trace.md) with zero setup,
[run three cases without API keys](#quick-start), or [run the live Mailpit demo](#run-the-demo).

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
4. **Acts within limits.** The Mailpit demo can send eligible free reminders automatically.
   The owner reviews paid offers, borrowing and supplier terms. An approved bill schedule
   can be applied to the ledger, and approved demo credit queues a new forecast.
5. **Shows its work.** Mission Control shows the simulation, agent turns, tool calls and tested
   plans as the run progresses. Control Center shows classification, approval and action receipts.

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
    H -->|eligible free outreach| I[Automatic Mailpit reminder]
    H -->|plan terms| J[Owner review]
    J --> K[Apply approved terms]
    E -.-> L[Mission Control<br/>and dashboard]
    M[Kill switch] -.->|guards processing and execution| C & G & K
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

**How we compare fixes.** Each fix reuses the random draws across all 5,000 futures. A conditional
test can show how much a payment by a specific date would help. The main forecast keeps the existing
payment assumptions while the customer response is unknown.

**Dated inputs.** The analyst uses payments and validated signals available on the business date.
The inbox data and forecast snapshot exclude the seed's scoring fields.

## Safety

Enforced in code, not in a prompt. Full details in [docs/SAFETY.md](docs/SAFETY.md).

| Action in the dashboard workflow | Rule |
|---|---|
| Forecasts and follow-up checks | Automatic through the worker |
| Free payment reminder | Automatic on opted-in Mailpit demo ledgers, with a known address and at most one reminder per invoice every 7 days |
| Bill schedule change | Owner reviews and applies the exact terms. Late dates and splits require supplier agreement. |
| Early-payment discount | Owner approval of the exact terms |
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

**A full demo run.** A dispute raised forecast shortfall risk to 11.36%. The analyst
tested alternatives and the worker automatically captured four reminders in Mailpit
within 2 minutes 23 seconds. The owner later approved simulated overdraft credit and
the new forecast saved 10.00% risk. DeepSeek used 132,614 tokens, or approximately
0.0077 Adaption credits at the rate recorded in the repo with uncached input.
See the [demo video trace](traces/demo-video-trace.md) for measured and conditional
results, action receipts and the separate owner decision.

![Fix lab: every plan the agent tested, side by side](docs/img/fix-lab.png)

## Quick start

To see a real run immediately, open the [demo video trace](traces/demo-video-trace.md)
and its [structured tool log](traces/demo-video-trace.json).

To run it locally with **Python 3.11+ and no credentials**:

```bash
git clone https://github.com/mattwongsl/CashFlowAgent_AGENTWARE.git
cd CashFlowAgent_AGENTWARE
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
mkdir -p out
PYTHONPATH=tests python -m test_analyst_scenarios > out/judge-scenarios.json
```

Open `out/judge-scenarios.json` to see a free bill-move plan, a plan that needs
overdraft approval and an unresolved case. These fixtures run the real forecast
and analyst tool logic with scripted model responses, zero API charges and zero
database or email setup.

## Run the demo

The live dashboard uses Node.js 18+, Mailpit, a dedicated [Supabase](https://supabase.com)
sandbox on the Free plan, and an Adaption account with inference credits for
`deepseek-v4-flash`. Mailpit handles all demo email on loopback. Gmail OAuth is optional
for the separate Gmail integration.

### Set up the synthetic ledger

From the repo root, with the Python environment above active, copy the example
and fill in these values **before applying the schema**:

```bash
cp -n .env.example .env
```

| Variable | Where to get it |
|---|---|
| `SUPABASE_URL`, `SUPABASE_SERVICE_KEY` | Project URL and server-side service role key from your Supabase sandbox |
| `SUPABASE_DB_URL` | Postgres URI from the same sandbox, including its database password. Use the Session pooler URI if direct connection fails. |
| `ADAPTION_API_KEY` | Adaption API key with inference credits |
| `DASHBOARD_API_TOKEN` | Generate a separate local key with `python -c "import secrets; print(secrets.token_urlsafe(32))"` |
| `DEMO_CONTROLS=1` | Included in `.env.example`. This enables the local test controls. |

Use a fresh sandbox. The reset command replaces its data:

```bash
python -m db.apply_schema
python -m seed.seed --reset
python -c 'from app import db; db.set_agent_control("demo_auto_reminders", {"on": True})'
```

The last command opts this sandbox into automatic, local-only reminder capture.
For the optional owner-approval segment, set `DEMO_AUTO_ACCEPT_OVERDRAFT=1` in
`.env` before starting the API and worker. Approved credit is then simulated
and a fresh forecast is queued.

### Start the local services

Run each line in its own terminal from the repo root:

```bash
mailpit --smtp 127.0.0.1:1025 --listen 127.0.0.1:8025
.venv/bin/python -m scripts.watch_email_forecasts --inbox mailpit --interval 5
.venv/bin/uvicorn dashboard_api.main:app --host 127.0.0.1 --port 8000 --env-file .env
cd frontend && npm ci && npm run dev
```

### Watch a case

1. Open **http://127.0.0.1:5173/workflow** and connect with the local dashboard key.
   Select an open invoice in **Control Center**, choose **Dispute** and click
   **Send test email**. The saved trace used NB-24224. Available invoices and
   risk vary with the seed date.
2. Open **Watch in Mission Control** from the new change. **Simulation** shows
   a sample of the cash paths and **Fix lab** shows the tested plans. The worker
   continues independently while these views are open.
3. Open **Action outcomes** and **http://127.0.0.1:8025** to see any eligible,
   automatically sent reminders. The worker records receipts when Mailpit
   accepts the messages. Forecasts within the risk limit continue monitoring
   and skip the analyst model call.
4. For a separate owner decision, review the exact plan terms. Only approve an
   overdraft in the synthetic sandbox. Cash Overview updates after the follow-up
   forecast. A reminder on its own leaves the existing payment assumptions in place.

For a self-cleaning simulation, use Mission Control's **Run the demo**, or run
`python -m app.mission --scenario demo`. It injects a late payment, a press
breakdown and a tax reassessment, then reports the plan and guardrail verdicts.
Use the email-triggered workflow above to demonstrate actual Mailpit receipts.

See [OUTBOUND_EMAIL.md](OUTBOUND_EMAIL.md) for the optional Gmail setup and the
[handoff guide](docs/analyst-handoff.md#follow-up-and-schedule-changes) for bank
CSV imports and supplier changes.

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
  learn from. Overdraft cost estimates cover modeled draw interest. Facility fees and owner draws
  are outside this demo.
- The dashboard uses one shared token: no per-user accounts, no TLS. Keep it on localhost.
- Gmail sending is a single-user prototype. Gmail accepting a message does not prove delivery, and a
  failure after sending starts needs manual reconciliation (see [OUTBOUND_EMAIL.md](OUTBOUND_EMAIL.md)).
- Gmail reminders and discount offers require plan approval. Configured demo reminders can be
  captured automatically in Mailpit. Simulated overdraft availability still requires owner approval.
- Model rate limits can delay or interrupt an investigation. Mission Control can show verified
  results from tests that completed before the delay.
- The standalone Mission Control runner polls the kill switch during a model request. The
  email-triggered analyst may finish its current request before the worker checks again.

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
