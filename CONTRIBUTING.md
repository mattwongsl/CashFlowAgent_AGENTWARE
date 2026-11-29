# Working on this repo (team of 3)

## Code goes in git, data doesn't

The repo holds the schema, the seed script and the app code. **`.env` is never committed**: share the
values privately (password manager or DM). `credentials.json` / `token.json` (Gmail) are git-ignored too.

## The seed is deterministic

`SEED = 42` everywhere. Anyone who runs `python -m seed.seed --reset` on the same day gets identical
data. Dates are relative to *today*, so two people seeding on different days get the same story shifted
in time. Never send database dumps around: just reseed. (`SEED_TODAY=YYYY-MM-DD` pins the date if you
need to compare exactly.)

## Two kinds of database

- **Your own dev database:** each of us has our own free Supabase project and our own `.env`. Reset it
  as often as you like.
- **One shared "demo" database:** for integration testing and the final demo. Reset it **only when
  everyone agrees**.

Why: the agent writes its own memory (`processed_emails`, `payment_signals`, `forecast_runs`, `actions`,
`event_log`). If two people run the agent against the same database, they mark each other's emails as
processed and stack forecasts on top of each other. One person's reset also wipes everyone else's state.

## The noise emails stay in the database on purpose

A real inbox is mostly junk, and ours is too (about 66% noise). Nothing gets deleted: the free code filter
writes `passed_filter=false` to `processed_emails` for junk, and only the rest goes further. That gives
us the demo stat: *"N emails in, M passed the free filter, K reached the model."*

## Changing `db/schema.sql` or `seed/scenario.py`

1. Commit, push, and **tell the team**.
2. Everyone runs:
   ```bash
   git pull
   python -m db.apply_schema
   ```
   Reseed your dev database only when you need a fresh fixture or when the seed data itself changed.
3. Only **one person edits `scenario.py` at a time**. It defines the whole story, and merge conflicts in
   it are painful. Run `python -m seed.seed --dry-run` before pushing: it fails loudly if the story no
   longer holds.

`apply_schema` uses `create table if not exists`, so adding a column to an existing table needs an
`alter table … add column if not exists …` line in `schema.sql` (or a full reset of your dev DB).

## Daily commands

```bash
git pull
python -m db.apply_schema            # only if schema.sql changed
python -m seed.seed --reset          # only if seed/scenario changed
python -m db.reset --agent-only --yes
python scripts/drip_email.py         # release a held-back story email
python -m scripts.inject_incidents --scenario demo   # healthy mode: inject the demo problems
```

## `app/db.py` is the contract between us

Nobody writes SQL or Supabase queries outside `app/db.py`. If you need a new query, add a function there
(type hints, docstring, returns plain dicts) and use it. The only exceptions are admin tools: `db/*` and
the bulk loader in `seed/seed.py` use psycopg directly.

Never pass `gt_*` email columns to the agent or the LLM. They exist only for scoring.

## Suggested split

| Person | Owns |
|--------|------|
| A | Data and the **Monte Carlo simulation** (sampling from `avg/std_days_late`, weekly p10/p50/p90, P(balance < 0)) |
| B | **Email pipeline**: free filter → classify → extract (promise / dispute / remittance → `payment_signals`), then the Gmail source |
| C | **Actions**: reminders, rescheduling bills, discount vs overdraft vs invoice finance, owner approval flow, frontend |

## Branching

No reviews or approvals are required on `main`. Everyone has write access and can merge their own work.

- **Small changes** (a fix, a doc tweak, a new helper in your own area): a PR is optional. Pushing straight
  to `main` is fine.
- **Pull requests** are still handy when you want a second pair of eyes. Open one, and if nobody has
  objected, merge it yourself (`gh pr merge --merge --delete-branch`).
- **Big changes** (`db/schema.sql`, `seed/scenario.py`, function signatures in `app/db.py`, anything that
  makes others reseed or change their code): **tell the group chat before pushing to `main`**.

Whichever way you go, keep `main` runnable: schema, seed and `verify_seed.py` must work after every push.

## Before the demo

1. On the **shared demo project**: `python -m seed.seed --reset` (full reseed, fresh dates).
2. `python -m db.reset --agent-only --yes`
3. `python scripts/verify_seed.py`: check that "STORY CONDITIONS: ALL OK" appears and that 2 emails are held back.
4. **Wake the free Supabase project the day before.** Free projects pause after about a week of
   inactivity, and un-pausing takes a few minutes.
