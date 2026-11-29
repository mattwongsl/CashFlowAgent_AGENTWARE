"""Kill switch: one action stops the agent, immediately, mid-run.

    python -m scripts.kill_switch on --reason "demo"     # stop everything
    python -m scripts.kill_switch off                    # allow runs again
    python -m scripts.kill_switch status

The flag lives in the database (`agent_control.kill_switch`), so it works across processes: any
worker checks it before every step and while waiting on a model call. When it is on:
  * loops stop before claiming the next item;
  * an in-flight model call is abandoned (its result is discarded, never acted on) and the claimed
    email is released for a later run, not finished;
  * every stop is written to the audit trail.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

from app import db

KEY = "kill_switch"
_cache: dict = {"t": 0.0, "on": False}


class Killed(RuntimeError):
    """Raised inside a run when the operator has pulled the kill switch."""


def is_killed(max_age: float = 0.0) -> bool:
    """True if the kill switch is on. max_age > 0 caches the DB read for that many seconds."""
    now = time.monotonic()
    if max_age and now - _cache["t"] < max_age:
        return _cache["on"]
    on = bool(db.get_agent_control(KEY).get("on"))
    _cache.update(t=now, on=on)
    return on


def set_kill(on: bool, reason: str = "", by: str = "operator") -> dict:
    value = {"on": bool(on), "reason": reason, "by": by, "at": datetime.now(timezone.utc).isoformat()}
    db.set_agent_control(KEY, value)
    _cache.update(t=0.0)
    from app.audit import audit
    audit("kill_switch", on=bool(on), reason=reason, by=by)
    return value


def check() -> None:
    """Raise Killed if the switch is on (call before every step)."""
    if is_killed():
        raise Killed("kill switch is on")


def run_with_kill_switch(fn, *args, poll: float = 0.25, **kwargs):
    """Run fn in a worker thread, polling the kill switch; on kill, abandon it (result discarded) and raise Killed."""
    import concurrent.futures
    check()
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    fut = pool.submit(fn, *args, **kwargs)
    try:
        while True:
            done, _ = concurrent.futures.wait([fut], timeout=poll)
            if done:
                return fut.result()
            if is_killed():
                fut.cancel()
                raise Killed("kill switch pulled during the call")
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
