# Mission Control

## Injecting individual seed incidents

In Mission Control, **Inject new information** lets you select the incident types provided by `seed/incidents.py`. This writes the same emails, bills, invoices or orders as the command-line injector; it does not remove existing incidents. Enable `DEMO_CONTROLS=1` and configure `SUPABASE_DB_URL` in the API's `.env`, apply the database schema, and seed the database first. The dashboard token is required.

Keep the separate worker running to process the incoming seed emails and queued bill/invoice changes:

```bash
source .venv/bin/activate
python -m scripts.watch_seed_emails --since YYYY-MM-DD
```

Replace the date with the books date displayed in Mission Control or an earlier date. The seed gives injected emails the latest bank-balance date, which must also not be in the future for the watcher to pick them up. The watcher skips the original seed backlog, and processes newly inserted or released story emails, newest arrivals first. It needs the seed metadata timestamp and the configured DeepSeek credentials. It polls for new work (it does not forecast on every poll). Check its terminal and **Agent actions** for progress and results. Injection alone does not start the watcher. Existing **Run the demo** buttons are separate and remove injected incidents before and after their runs, including incidents created using this control.

In **Agent actions**, choose the business date used by the forecast. Forecast activity includes pending, processing, completed and failed jobs; a queue entry alone does not mean a recommendation exists. The latest investigation is displayed first and recent previous runs are available under **Earlier investigations**. Earlier bundles are shown for context only: review the latest terms before approving. A monitor result may require no action, and an incomplete or unresolved investigation may not produce a bundle. The watcher can send approved invoice reminders and discount offers via Gmail using fixed templates; it does not use the separate DeepSeek draft generator for those bundles. It records Gmail submissions under **Outbound emails**. Other action types are not dispatched by the email worker.

Mission Control is the live view of one full agent run ("mission"): a problem arrives, the email pipeline reads it, the forecast simulates 5,000 futures, the cash-risk agent investigates and tests fixes, and the guardrails decide what can happen on its own. Every step is written to `event_log` with `details.run_id = <mission id>` and streamed to the page as it happens.

## Run it

From the project root, with the dashboard API's `.env` set up (see the README's *Local dashboard* section):

```bash
# .env (never commit it)
DASHBOARD_API_TOKEN=<long random string>   # python -c "import secrets; print(secrets.token_urlsafe(32))"
DEMO_CONTROLS=1                            # enables the Run / Inject / Reset buttons; leave unset outside demos
CASH_RISK_MAX_TOOL_CALLS=40                # tool-call budget per mission (optional; analyst default is 40)

.venv/bin/uvicorn dashboard_api.main:app --host 127.0.0.1 --port 8000 --env-file .env
cd frontend && npm install && npm run dev
```

Open `http://127.0.0.1:5173/mission` and paste the token, or open `http://127.0.0.1:5173/mission#key=<token>` (the fragment never reaches a server; the page stores the key in session storage and removes it from the address bar).

Reseed on the day you demo (`python -m seed.seed --reset`): the business date is the latest bank balance, and signals dated after it are ignored as "future". The page shows a warning when the books are behind today.

## Pages

| Page | What it shows |
|---|---|
| **Mission** | Risk dial, bank balance and safe-to-spend, the futures fan chart, the live step-by-step timeline, the agent's state, token and credit usage, the chosen plan and each guardrail verdict. |
| **Simulation** | 160 of the 5,000 simulated futures in 3D (drag to rotate), before and after the plan, the day-by-day chance of being below zero, and each cash gap with its causes. |
| **Fix lab** | Every fix the agent simulated, ranked on the same futures (common random numbers), plus the requests its own tools refused. Fills in live during a run. |
| **Audit** | Replay any run event by event, the guardrail decisions, the Trap Pack summary and all past runs. |
| **Ledger** | The existing read-only dashboard. |

The dock at the bottom starts runs: **Run the demo** (late payment + press breakdown + tax reassessment, fixable without the bank), **Hard case** (bigger problems: the honest answer is "talk to the bank"), **3 random problems**, and **Daily check** (no injection). The default pace is zero. Use the slider to add a pause between steps for a recording. **Reset** removes injected problems and agent output (`db.reset.agent_only_reset`). The **kill switch** in the top bar stops a run between steps and cancels in-flight model calls.

Every demo run removes its own injected problems when it ends, whether it was resolved, killed or failed (the timeline shows "Books restored"), so the shared database is never left with fake problems in it. The mission record and the audit trail keep the full story.

Injected problems arrive as ordinary data (emails, bills, orders). The agent is not told they were injected and never reads the `incidents` table or any `gt_*` column.

## From the command line

```bash
python -m app.mission --scenario demo --pace 0.6     # same run, no browser needed
python -m app.mission --random 3 --seed 7
python -m app.mission                                 # daily check
```

Each mission is also saved to `out/missions/<id>.json` (ignored by git).

## API

All endpoints need `Authorization: Bearer $DASHBOARD_API_TOKEN`. Buttons that change data also need `DEMO_CONTROLS=1`.

| Endpoint | |
|---|---|
| `GET /api/mission/state` | business date, balance, running and latest missions, kill switch |
| `POST /api/mission/run` | `{scenario: "demo" \| "demo3"}` or `{random_n: 1-5, seed}`, plus `pace` (≤3 s) and `risk_limit`. One mission at a time. |
| `GET /api/mission/runs/{id}` | the mission record (forecast, plan, after, actions, tests, usage) |
| `GET /api/mission/events?run_id=&after_id=` | the event stream, append-only |
| `POST /api/mission/kill` | `{on: true, reason}` |
| `POST /api/mission/reset` | agent-only reset |
| `GET /api/mission/trap-pack` | latest Trap Pack results |

## Model usage

The analyst can compare several plans in one turn. For an overdraft, `size_overdraft` calculates the
smallest limit that meets the risk threshold on the simulated paths and tests up to the recorded
facility limit. The full trace stays in the report, with shorter summaries sent to the model.

The app leaves request pacing to the provider by default. Set `ADAPTION_CALLS_PER_MINUTE` to add
local pacing. On a 429, the mission waits and retries only if the required delay fits
`CASH_RISK_MAX_RATE_LIMIT_WAIT_SECONDS` (10 seconds by default). If a longer wait is needed, it can
hand over an already verified plan or show the partial investigation.
