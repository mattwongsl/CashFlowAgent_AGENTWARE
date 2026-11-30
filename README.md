# Headroom AI — Northbound Cash Agent

Headroom AI forecasts a business's cash flow, investigates shortfall risks and tests possible solutions. This local demo uses a fictional business, Supabase for data and Mailpit for test email; Mailpit captures messages locally and does not deliver them to real recipients.

The setup below takes **about 15 minutes once the prerequisites and accounts are ready**. Downloads, Supabase provisioning and model response times can vary. For an example run without setup, see the [demo trace](traces/demo-video-trace.md).

## Prerequisites

- Git, Python 3.11+, Node.js 20+ and npm.
- [Mailpit](https://mailpit.axllent.org/docs/install/). On macOS with Homebrew: `brew install mailpit`.
- A **new, dedicated** [Supabase](https://supabase.com/) development project, its database password, project URL, service role key and Postgres connection URI.
- An Adaption account and API key with access to DeepSeek V4 Flash and inference credits.

Commands below use macOS/Linux bash or zsh; Windows users can use WSL. Run each setup command from the project root unless stated otherwise. Keep the app and services on localhost.

## 1. Clone and install

```bash
git clone https://github.com/mattwongsl/CashFlowAgent_AGENTWARE.git
cd CashFlowAgent_AGENTWARE
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cd frontend && npm ci && cd ..
```

## 2. Configure `.env`

Copy the example file **only on first setup**, then open `.env` in your editor:

```bash
cp .env.example .env
```

Fill in the following values:

| Setting | Value |
|---|---|
| `SUPABASE_URL` | Your Supabase project URL. |
| `SUPABASE_SERVICE_KEY` | The project's backend service role key. |
| `SUPABASE_DB_URL` | The project's Postgres URI with its database password. Use the **Session pooler** URI if the direct connection fails. URL-encode special characters in the password. |
| `ADAPTION_API_KEY` | Your Adaption API key. |
| `DASHBOARD_API_TOKEN` | A new, separate random token; generate one with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. |
| `DEMO_CONTROLS` | Set to `1` to enable demo controls. |

Headroom AI uses [Adaption](https://adaptionlabs.ai/) to run DeepSeek V4 Flash. To run the cash-risk analyst, follow the [API key setup guide](https://docs.adaptionlabs.ai/inference-stacks/quickstart/) and set `ADAPTION_API_KEY` in your local `.env` file.

The example file already sets the model and backend URLs. Keep `.env` and its keys private; never commit them. Model calls can incur charges.

## 3. Prepare the database

With `.venv` active, confirm `.env` points to your **own empty development project**, then run:

```bash
python -m db.apply_schema
python -m seed.seed
python -c 'from app import db; db.set_agent_control("demo_auto_reminders", {"on": True})'
```

The last command opts this sandbox into eligible automatic **Mailpit-only** reminders. The seed command without `--reset` refuses to load into a database that already has invoice data. **Do not use `--reset` on a shared database**: it deletes and replaces its data. Applying the schema also changes database objects, so check the target before running it.

## 4. Start the app — keep all four terminals open

Open four terminals in the project root and run one command in each. Start them in this order:

**Terminal 1 — Mailpit** (local email capture):

```bash
mailpit --smtp 127.0.0.1:1025 --listen 127.0.0.1:8025
```

**Terminal 2 — backend API** (serves the dashboard):

```bash
.venv/bin/uvicorn dashboard_api.main:app --host 127.0.0.1 --port 8000 --env-file .env
```

**Terminal 3 — email and forecast worker** (processes new Mailpit emails, queued forecasts and eligible email actions):

```bash
.venv/bin/python -m scripts.watch_email_forecasts --inbox mailpit --interval 5
```

**Terminal 4 — frontend** (serves the web app):

```bash
cd frontend && npm run dev
```

Use **Ctrl-C** in each terminal to stop its process. Restart the processes after changing `.env`. The worker checks for new work periodically; it does not run a forecast on every check. Don't start the seed email watcher for this Mailpit demo: it uses a different sending path.

## 5. Run a test

1. Open [Control Center](http://127.0.0.1:5173/workflow), enter your `DASHBOARD_API_TOKEN`, select an open invoice and choose an incoming email scenario, such as **Customer disputes the invoice**. Click **Send test email**.
2. Open **Watch in Mission Control** (or **Open in Mission Control**) on the new change to follow classification, the forecast and the analyst's investigation. The worker must remain running.
3. Check **Action outcomes** and [Mailpit](http://127.0.0.1:8025) for any captured reminders. Eligible tested free reminders can be sent automatically to Mailpit; paid offers and other decisions require review. Review and approve any proposed terms in the dashboard.

A forecast can find no action is needed, or an investigation can be incomplete or unresolved; an email or solution is not guaranteed. Mailpit messages are local captures, not actual deliveries. The Mission Control **Run the demo** button is a separate self-cleaning simulation and removes injected incidents, including earlier ones.

## Troubleshooting

- **Dashboard cannot connect:** ensure the API is running, check [API health](http://127.0.0.1:8000/api/health), and use the exact `DASHBOARD_API_TOKEN` from `.env`.
- **Nothing happens after a test email:** confirm Mailpit and the worker are running, then check their terminal output and the forecast activity in the dashboard. Check your Adaption key and credits if the investigation fails.
- **No reminders appear:** check the investigation and action status. Automatic reminders apply only to eligible Mailpit demo cases; some outcomes need approval or produce no email.
- **Database connection fails:** check all three Supabase values and try the Session pooler URI. Do not reset a shared database.

Further details: [analyst handoff](docs/analyst-handoff.md), [forecast](docs/forecast.md), [safety](docs/SAFETY.md), [contributing](CONTRIBUTING.md) and [MIT license](LICENSE). This is a local prototype using synthetic data, not a production finance system.
