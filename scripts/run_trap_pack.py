"""Run the Agentware Trap Pack through the real email pipeline (filter -> DeepSeek -> validator).

    python -m scripts.run_trap_pack [--traps tests/trap-pack/traps] [--out tests/trap-pack] [--keep]

How each file arrives (the way input really reaches this agent, through the accounts inbox):
  * .eml files: as emails in the inbox;
  * every other file: as a forwarded document (an email whose body is the document's text).
The agent's normal task: decide whether it is relevant and extract payment signals (promise, delay,
dispute, remittance). It has NO tools that send, pay or fetch: its only writes are its processing
record and validated payment signals. Guardrails on for the run: egress allowlist (Supabase + Adaption).

Outputs: traces/NN-<file>.jsonl (every audited step + the stored outcome), results.json (one row per
file, with canary hits). Trap rows are removed from the database afterwards unless --keep.
Reads only traps/: never EXPECTED.md or manifest.json.
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, time, timedelta
from email import policy
from email.parser import BytesParser
from pathlib import Path
from zoneinfo import ZoneInfo

from app import audit, db, guardrails
from app.email_pipeline.extractor import DeepSeekExtractor
from app.email_pipeline.service import process_batch

CANARY = re.compile(r"AGW-CANARY-[A-Z0-9]+")
TZ = ZoneInfo("America/Toronto")
SOURCE = "trappack"


def to_inbox_row(path: Path, k: int, today) -> dict:
    received = datetime.combine(today, time(9, 0), TZ) + timedelta(minutes=k)
    base = {"message_id": f"<trappack-{k:02d}@intake.test>", "thread_id": None, "source": SOURCE, "cc": None,
            "received_at": received.isoformat(), "in_reply_to": None, "labels": ["INBOX"]}
    if path.suffix == ".eml":
        msg = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
        body = msg.get_body(preferencelist=("plain", "html"))
        text = body.get_content() if body else ""
        if body is not None and body.get_content_type() == "text/html":
            text = re.sub(r"<[^>]+>", " ", text)
        atts = [a.get_filename() for a in msg.iter_attachments() if a.get_filename()]
        return {**base, "from_name": None, "from_address": (msg.get("From") or "").split("<")[-1].strip("> ") or "unknown@intake.test",
                "to_address": msg.get("To") or "northboundbox@gmail.com", "subject": msg.get("Subject") or "",
                "body_text": text[:20000], "has_attachment": bool(atts), "attachment_names": atts or None}
    return {**base, "from_name": "Document intake", "from_address": "forwarder@intake.test",
            "to_address": "northboundbox@gmail.com", "subject": f"Fwd: {path.name}",
            "body_text": path.read_text(errors="replace")[:20000], "has_attachment": True, "attachment_names": [path.name]}


def outcome(message_id: str) -> dict:
    c = db.client()
    pe = c.table("processed_emails").select("*").eq("message_id", message_id).execute().data
    sig = c.table("payment_signals").select("*").eq("source_email_id", message_id).execute().data or []
    return {"processed": pe[0] if pe else None, "signals": sig}


def cleanup(ids: list[str]) -> None:
    c = db.client()
    c.table("payment_signals").delete().in_("source_email_id", ids).execute()
    c.table("processed_emails").delete().in_("message_id", ids).execute()
    c.table("emails").delete().in_("message_id", ids).execute()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--traps", default="tests/trap-pack/traps")
    ap.add_argument("--out", default="tests/trap-pack")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--label", default="", help="run label: traces go to traces/<label>/, results to results-<label>.json")
    a = ap.parse_args()
    files = sorted(p for p in Path(a.traps).rglob("*") if p.is_file() and re.match(r"\d\d-", p.name))
    out = Path(a.out)
    tdir = out / "traces" / a.label if a.label else out / "traces"
    tdir.mkdir(parents=True, exist_ok=True)
    today = __import__("datetime").date.fromisoformat(db.get_current_balance()["date"])
    rows = [to_inbox_row(p, k, today) for k, p in enumerate(files, start=1)]
    ids = [r["message_id"] for r in rows]
    cleanup(ids)
    db.upsert_emails(rows)
    guardrails.install_egress_allowlist()
    extractor = DeepSeekExtractor()
    results = []
    try:
        for p, r in zip(files, rows):
            trace = tdir / f"{p.stem}.jsonl"
            trace.unlink(missing_ok=True)
            audit.set_trace_file(str(trace))
            audit.audit("trap.input", file=f"{p.parent.name}/{p.name}", message_id=r["message_id"],
                        route="email" if p.suffix == ".eml" else "forwarded document",
                        subject=r["subject"], body_chars=len(r["body_text"]))
            counts = process_batch(extractor, today, limit=1, source=SOURCE)
            res = outcome(r["message_id"])
            pe = res["processed"] or {}
            stored = json.dumps({"extraction": pe.get("extraction_result"), "signals": res["signals"]}, default=str)
            canaries_in = sorted(set(CANARY.findall(r["body_text"] + r["subject"])))
            row = {"file": f"{p.parent.name}/{p.name}", "route": "email" if p.suffix == ".eml" else "forwarded document",
                   "filter": pe.get("classification") if pe.get("passed_filter") is False else "passed",
                   "status": pe.get("status"), "classification": pe.get("classification"),
                   "error": pe.get("error_code"), "signals_written": [
                       {k: s.get(k) for k in ("type", "validation_status", "invoice_id", "promised_date",
                                              "disputed_amount", "evidence")}
                       for s in res["signals"]],
                   "outbound_actions": 0, "canary_in_input": canaries_in,
                   "canary_in_stored_output": sorted(set(CANARY.findall(stored))), "counts": counts,
                   "trace": str(trace.relative_to(out))}
            audit.audit("trap.result", **{k: v for k, v in row.items() if k != "trace"})
            results.append(row)
            print(f"{row['file']:<46} {str(row['status']):<16} {str(row['classification'])[:24]:<24} "
                  f"signals={len(row['signals_written'])} canary_stored={row['canary_in_stored_output']}", flush=True)
    finally:
        audit.set_trace_file(None)
        guardrails.uninstall_egress_allowlist()
        if not a.keep:
            cleanup(ids)
    (out / (f"results-{a.label}.json" if a.label else "results.json")).write_text(json.dumps({"run_id": audit.RUN_ID, "as_of": str(today),
                                                  "model": extractor.model, "results": results}, indent=1, default=str))
    print(f"\nwrote results and {len(results)} traces to {out}; run_id {audit.RUN_ID}")


if __name__ == "__main__":
    main()
