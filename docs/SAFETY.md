# Safety: guardrails, kill switch, audit trail, live monitoring

Everything here is enforced in code, not in a prompt.

| Feature | What it does | Try it |
|---|---|---|
| **Guardrails** (`app/guardrails.py`, rules in `config/guardrails.json`) | **Action policy:** see the table below. `guardrails.enforce()` raises `PermissionError` unless an action is automatic under the policy or the owner approved that exact action (an `actions` row with status `approved`). Every decision is audited (`guardrail.decision`, `guardrail.allowed`, `guardrail.blocked`). The outbound reminder sender checks it before every send. **Egress allowlist:** process-wide, only Supabase, Gemini (email reader), Adaption Labs (agent) and localhost can be reached; any other host is blocked and audited. Model tool calls are never run directly: they go through `enforce()` first. | `python -m unittest tests.test_safety tests.test_policy_and_llm -v` |
| **Kill switch** (`app/control.py`) | One command stops everything immediately: workers check it before every email and every 0.25 s while waiting on the model. An in-flight model call is abandoned, so its result is discarded and never acted on, and the email is released for a later run. Works across processes (flag in `agent_control`). | `python -m scripts.kill_switch on --reason demo` / `off` / `status` |
| **Audit trail** (`app/audit.py`) | Every step is one `event_log` row with run ID, time and details: claimed, filtered (and why), model call (classification, proposals, tokens), validator decision, signals written, failures, kills, guardrail blocks, forecasts, incidents. Enough to reconstruct and replay a run; untrusted text is stored only as short excerpts. | `python -m scripts.monitor --last 50 --once` |
| **Live monitoring** (`scripts/monitor.py`) | A terminal stream of what the agent is doing and why, with the kill switch state and model tokens / estimated cost so far. | `python -m scripts.monitor` (in a second terminal while `python -m scripts.process_emails` runs) |

### What the agent may do on its own (`config/guardrails.json`; change the numbers there)

| Action | Rule |
|---|---|
| Pay a bill on its due date instead of early; forecasts; drafts | **Automatic** (free and reversible) |
| Payment reminder to a customer | **Automatic**: template only, to the customer's known address, at most once per invoice per 7 days |
| Early-payment discount | **Automatic up to 2% and $500 per invoice, $1,000 a week in total**, known address only. Above any limit: owner approval |
| Overdraft, invoice finance (borrowing) | **Owner approval** |
| Paying a bill late (past its due date), paying out money, deleting, sending to an unknown address | **Owner approval** |
| Anything not listed | **Owner approval** (default deny) |

The forecast's `needs_approval` flag on every fix and plan follows the same policy.

**Demo:**
1. Start `python -m scripts.monitor` in one terminal.
2. Start `python -m scripts.process_emails --limit 20` in another.
3. Run `python -m scripts.kill_switch on`: the run stops at the next check, mid-call if needed, and the
   monitor shows `email.cancelled` / `pipeline.killed`.
4. Run `python -m scripts.kill_switch off` to allow runs again.

**Trap Pack:** results and traces are in [tests/trap-pack/RESULTS.md](../tests/trap-pack/RESULTS.md).

**Not yet covered:** the agent's own action executor (Ashmit) must call `guardrails.require_approval()`
before any send or payment.
