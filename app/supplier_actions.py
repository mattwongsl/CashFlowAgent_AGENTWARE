"""Review and apply an approved schedule change using the current cash snapshot."""
from datetime import date
import hashlib
import json

from app import control, db
from app.cash_risk_analyst import SplitSupplierPayment
from forecast.api import compare_forecast, run_forecast
from forecast.changes import DeferBill, MoveBillToDueDate
from forecast.inputs import build_inputs, load_snapshot


def preview(action_id: int, as_of: date) -> dict:
    action = db.get_action(action_id) or {}
    terms = action.get("details") or {}
    kind = action.get("type")
    if (kind not in {"reschedule_bill", "split_supplier_payment"} or
        action.get("target_type") != "bill" or action.get("status") != "approved"):
        raise ValueError("Choose an approved bill action.")
    needs_confirmation = kind == "split_supplier_payment" or bool(terms.get("verification_needed"))
    bill_id = action["target_id"]
    snapshot = load_snapshot(as_of, 13)
    bill = next((row for row in snapshot["upcoming_bills"] if row["id"] == bill_id and row["is_movable"]), None)
    if bill is None:
        raise ValueError("The bill is no longer open and movable.")

    if kind == "split_supplier_payment":
        dates = [row["pay_on"] for row in terms["installments"]]
        fee = terms["fee"]
        schedule = "\n".join(f'CAD ${row["amount"]:,.2f} on {row["pay_on"]}' for row in terms["installments"])
        lever = SplitSupplierPayment(bill_id, terms["installments"], fee)
    else:
        dates = [terms["new_pay_date"]]
        fee = 0
        schedule = f"Payment on {dates[0]}"
        lever = DeferBill(bill_id, dates[0]) if needs_confirmation else MoveBillToDueDate(bill_id)
        if (bill.get("scheduled_pay_date") or bill["due_date"]) != terms["old_pay_date"]:
            raise ValueError("The bill's scheduled date changed since approval.")
    if any(date.fromisoformat(day) <= as_of for day in dates):
        raise ValueError("The forecast can only preview future payment dates.")
    signals = db.get_payment_signals(as_of, statuses=("validated",))
    inputs = build_inputs(as_of, snapshot=snapshot, signals=signals)
    baseline, sim, _ = run_forecast(inputs=inputs, return_sim=True)
    comparison, after = compare_forecast(inputs, baseline, sim, [lever])
    result = {"action_id": action_id, "as_of": as_of.isoformat(), "requires_confirmation": needs_confirmation,
              "pay_before": baseline.p_shortfall_91d, "pay_after": after.p_shortfall_91d,
              "expected_gap_before": comparison.expected_gap_before, "expected_gap_after": comparison.expected_gap_after,
              "first_risky_day": after.first_risky_day}
    result["review_digest"] = hashlib.sha256(
        json.dumps({"result": result, "terms": terms}, sort_keys=True, default=str).encode()).hexdigest()
    if needs_confirmation:
        recipient = f'To: {bill["supplier_email"]}\n' if bill.get("supplier_email") else ""
        reference = bill.get("reference") or bill["description"] or f"bill {bill_id}"
        result["draft"] = (f"{recipient}Subject: Payment schedule request for {reference}\n\n"
                           f"Could you confirm these proposed payment terms in writing?\n\n{schedule}\n"
                           f"Total schedule fee: CAD ${fee:,.2f}\n\n"
                           "Please confirm the amounts, dates and fee, or let us know what terms you can offer.")
    return result


def apply(action_id: int, as_of: date, confirmation: str | None, review_digest: str) -> dict:
    control.check()
    if (db.get_action(action_id) or {}).get("status") == "done":
        return db.apply_approved_bill_action(action_id, confirmation)
    current = preview(action_id, as_of)
    if current["review_digest"] != review_digest:
        raise ValueError("The current forecast or terms changed. Preview the schedule again.")
    if current["requires_confirmation"] and not (confirmation or "").strip():
        raise ValueError("Record the supplier's agreement to the exact dates, amounts and fee.")
    return db.apply_approved_bill_action(action_id, confirmation)
