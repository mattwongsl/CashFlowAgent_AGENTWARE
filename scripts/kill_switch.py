"""Kill switch: stop every agent run immediately.

    python -m scripts.kill_switch on --reason "demo"
    python -m scripts.kill_switch off
    python -m scripts.kill_switch status
"""
import argparse

from app import control, db


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("state", choices=("on", "off", "status"))
    ap.add_argument("--reason", default="")
    a = ap.parse_args()
    if a.state == "status":
        v = db.get_agent_control(control.KEY)
        print(f"kill switch: {'ON' if v.get('on') else 'off'}  {v}")
        return
    v = control.set_kill(a.state == "on", a.reason)
    print(f"kill switch {'ON: running agents stop at their next check (within ~0.5 s)' if v['on'] else 'off'}")


if __name__ == "__main__":
    main()
