"""Boundary for translating forecast output to an existing action record.

The new forecasting table is not defined yet. Replace/extend this adapter when
its schema is agreed; do not treat arbitrary model text as a database query.
"""
from app import db


def get_proposed_reminder(action_id: int) -> dict:
    action = db.get_action(action_id)
    if not action or action.get("type") != "reminder" or action.get("target_type") != "invoice":
        raise ValueError("Expected an invoice reminder action")
    if action.get("status") != "proposed" or action.get("draft_text") is not None:
        raise ValueError("Action must be proposed and have no existing draft")
    return action
