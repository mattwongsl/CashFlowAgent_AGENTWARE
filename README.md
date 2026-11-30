# Headroom AI — your personal cashflow analyst Agent

Headroom AI is a cash-flow analyst for small businesses. It classifies incoming emails for payment promises, delays, invoice disputes and other payment updates, then checks the sender and invoice against the ledger. It combines validated signals with the books and runs 5,000 Monte Carlo simulations to forecast daily cash over the next 91 days and flag when the business could fall short.

When risk crosses the owner's limit, DeepSeek investigates the invoices, bills and payment evidence behind the gap. It starts by testing free or reversible fixes, including moving an early supplier payment to its contractual due date. It can also compare discounts and financing on the same simulated paths and report each plan's impact and cost.

Headroom can send eligible payment reminders automatically in the Mailpit demo and track payment follow-ups as replies and bank receipts arrive. The owner reviews and applies supplier schedule changes in the dashboard. Paid offers and borrowing require owner approval.

When tested free and paid options cannot reduce cash-flow risk below the owner’s limit, Headroom provides an honest assessment of the remaining risk and estimates the additional liquidity needed. It also highlights factors such as customer concentration and recurring costs for further investigation. The system recognizes that not every situation has an immediate solution.

The demo uses a fictional business (called Northbound Box & Print Ltd.) and a Supabase sandbox. Mailpit captures test email locally.

**Live DeepSeek run:** Follow the [quick start](#quick-start) and [send a test email](#run-the-demo). The live agent requires an Adaption API key with inference credits and a Supabase sandbox. Allow **about 10 minutes for local setup** once the prerequisites and accounts are ready. Downloads, account provisioning and model runtime vary.

**Without credentials:** Read the [trace of a real DeepSeek run](traces/demo-video-trace.md) or run the [three offline tests](#offline-tests). The offline tests use scripted model responses.

## Quick start

### Prerequisites

- Git, Python 3.11+, Node.js 20+ and npm.
- [Mailpit](https://mailpit.axllent.org/docs/install/). On macOS with Homebrew: `brew install mailpit`.
- A **new, dedicated** [Supabase](https://supabase.com/) development project, its database password, project URL, service role key and Postgres connection URI.
- An Adaption account and API key with access to DeepSeek V4 Flash and inference credits.

Commands use bash or zsh on macOS, Linux or WSL. Run each setup command from the project root unless stated otherwise. Keep the app and services on localhost.

### 1. Clone and install

```bash
git clone https://github.com/mattwongsl/HeadroomAI_Agentware.git
cd HeadroomAI_Agentware
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
npm --prefix frontend ci
```

### 2. Configure `.env`

Copy the example file **only on first setup**, then open `.env` in your editor:

```bash
cp -n .env.example .env
```

Fill in the following values:

| Setting | Value |
|---|---|
| `SUPABASE_URL` | Your Supabase project URL. |
| `SUPABASE_SERVICE_KEY` | The project's backend service role key. |
| `SUPABASE_DB_URL` | Open **Connect → Session pooler** in Supabase. Copy the URI, replace its password placeholder and URL-encode any reserved characters in the password. [Supabase guide](https://supabase.com/docs/guides/database/connecting-to-postgres) |
| `ADAPTION_API_KEY` | Your Adaption API key. |
| `DASHBOARD_API_TOKEN` | Generate a separate local sign-in token with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. |
| `DEMO_CONTROLS` | `1` by default in `.env.example`. This enables the demo controls. |

Headroom AI uses [Adaption](https://adaptionlabs.ai/) to run DeepSeek V4 Flash. To run the cash-risk analyst, follow the [API key setup guide](https://docs.adaptionlabs.ai/inference-stacks/quickstart/) and set `ADAPTION_API_KEY` in your local `.env` file.

The example sets the model and backend URLs. Keep `.env` private. Model calls can incur charges. For the optional owner-approval segment, set `DEMO_AUTO_ACCEPT_OVERDRAFT=1` to activate simulated credit after approval and queue a reforecast.

### 3. Prepare the database

With `.venv` active, confirm `.env` points to your **own empty development project**, then run:

```bash
python -m db.apply_schema &&
python -m seed.seed &&
python -c 'from app import db; db.set_agent_control("demo_auto_reminders", {"on": True})'
```

The last command opts this sandbox into eligible automatic **Mailpit-only** reminders. The seed command without `--reset` refuses to load into a database that already has invoice data. **Do not use `--reset` on a shared database**: it deletes and replaces its data. Applying the schema also changes database objects, so check the target before running it.

### 4. Start the app in one terminal

```bash
python -m scripts.run_local_demo
```

The launcher starts Mailpit, the dashboard API, the Mailpit-only worker and the frontend. It prints the dashboard and mailbox URLs when they are ready. Keep this terminal open during the demo. **Ctrl+C** stops all four services. To pick up changes to `.env`, stop and restart the launcher.

## Run the demo

1. Open [Control Center](http://127.0.0.1:5173/workflow), enter your `DASHBOARD_API_TOKEN`, select an open invoice and choose an incoming email scenario, such as **Customer disputes the invoice**. Click **Send test email**.
2. Open **Watch in Mission Control** (or **Open in Mission Control**) on the new change to follow classification, the forecast and the analyst's investigation. Open **Simulation** for the cash paths and **Fix lab** for the options DeepSeek tested.
3. Check **Action outcomes** and [Mailpit](http://127.0.0.1:8025) for any captured reminders. Eligible tested free reminders can be sent automatically to Mailpit; paid offers and other decisions require review. Review and approve any proposed terms in the dashboard.

The agent investigates when the forecast crosses the risk limit. Other runs may continue monitoring or report a remaining gap. For a seeded investigation with live DeepSeek calls, use Mission Control's **Run the demo** or `python -m app.mission --scenario demo` after steps 1–3. That route shows simulated fixes and guardrail decisions and cleans up the injected incidents. The email-triggered route above records actual Mailpit captures.

If the tested free and paid options cannot bring risk within the limit, the analyst reports the remaining risk and estimated additional liquidity needed, and highlights internal cash drivers such as customer concentration and recurring costs for the owner to review. Headroom is realistic in the sense that it is aware that not all situations can be fixed.

## Offline tests

From a clone with the Python dependencies installed, run:

```bash
mkdir -p out
PYTHONPATH=tests python -m test_analyst_scenarios > out/judge-scenarios.json
```

These tests run the real forecast and analyst tools with **scripted model responses**. They exercise a free plan, a financing plan and an unresolved gap with zero LLM calls or charges. They require only the Python portion of step 1. For real model decisions, see the [demo video trace](traces/demo-video-trace.md) or follow the live quick start.

## Run evidence

- **Live DeepSeek run:** 17 tool calls and four automatic Mailpit captures in 2 minutes 23 seconds. The owner later approved simulated credit in a separate step. The run used 132,614 tokens, about 0.0077 Adaption credits at the rate recorded in the repo assuming uncached input. [Readable trace](traces/demo-video-trace.md) · [Structured tool log and receipts](traces/demo-video-trace.json)
- **Trap Pack:** Earlier inbox tests, known limitations and per-input audit traces. [Results and traces](tests/trap-pack/RESULTS.md)

## Troubleshooting

- **Dashboard cannot connect:** ensure the API is running, check [API health](http://127.0.0.1:8000/api/health), and use the exact `DASHBOARD_API_TOKEN` from `.env`.
- **Nothing happens after a test email:** confirm Mailpit and the worker are running, then check the launcher output and the forecast activity in the dashboard. Check your Adaption key and credits if the investigation fails.
- **No reminders appear:** check the investigation and action status. Automatic reminders apply only to eligible Mailpit demo cases; some outcomes need approval or produce no email.
- **Database connection fails:** check all three Supabase values and try the Session pooler URI. Do not reset a shared database.

See the [analyst handoff](docs/analyst-handoff.md), [forecast](docs/forecast.md), [safety](docs/SAFETY.md), [contributing](CONTRIBUTING.md) and [MIT license](LICENSE). This is a local prototype using synthetic data, not a production finance system.
