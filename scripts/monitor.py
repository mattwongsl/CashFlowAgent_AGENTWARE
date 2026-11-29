"""Live monitor: what the agent is doing and why, as it happens.

    python -m scripts.monitor              # follow new events (Ctrl-C to stop)
    python -m scripts.monitor --last 50    # show the last 50 events, then follow

Reads the audit trail (`event_log`): current step, the email being worked on, filter decisions, model
calls with tokens, validator decisions, signals written, guardrail blocks, kill switch, forecasts.
Shows the kill switch state, Gemini tokens (email reader) and Adaption credits (agent) so far.
"""
import argparse
import time

from app import db

PRICE_PER_M = {"in": 0.10, "out": 0.40}     # USD per million tokens (flash-lite class; estimate)


def fmt(e: dict) -> str:
    d = e.get("details") or {}
    step = e.get("step", "")
    keys = ("message_id", "decision", "status", "classification", "reason", "signals", "tokens_in", "tokens_out",
            "model", "purpose", "credits", "allowed", "tool_calls",
            "invoice_number", "error", "action", "host", "p_shortfall", "on", "counts")
    bits = [f"{k}={d[k]}" for k in keys if k in d and d[k] not in (None, "", [])]
    return f"{str(e.get('ts', ''))[11:19]}  {step:<26} " + "  ".join(bits)[:150]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--last", type=int, default=20)
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--once", action="store_true")
    a = ap.parse_args()
    rows = db.client().table("event_log").select("*").order("id", desc=True).limit(a.last).execute().data or []
    rows.reverse()
    last = rows[-1]["id"] if rows else 0
    tin = tout = 0
    credits = 0.0
    for e in rows:
        print(fmt(e))
    try:
        while not a.once:
            for e in db.get_events(last):
                last = e["id"]
                d = e.get("details") or {}
                if d.get("provider") == "adaption":
                    credits += float(d.get("credits") or 0)
                else:
                    tin += int(d.get("tokens_in") or 0)
                    tout += int(d.get("tokens_out") or 0)
                print(fmt(e), flush=True)
            kill = db.get_agent_control("kill_switch").get("on")
            cost = tin / 1e6 * PRICE_PER_M["in"] + tout / 1e6 * PRICE_PER_M["out"]
            print(f"\r[kill switch {'ON ' if kill else 'off'} | Gemini tokens in {tin:,} out {tout:,} (~${cost:.4f}) | "
                  f"Adaption credits {credits:.6f}]", end="", flush=True)
            time.sleep(a.interval)
    except KeyboardInterrupt:
        print("\nstopped")


if __name__ == "__main__":
    main()
