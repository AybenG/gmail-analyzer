"""
V3 Rollback — undo previously executed actions.

What can be rolled back:
  archive → re-add INBOX label (fully reversible)
  label   → remove the applied label (fully reversible)

What cannot be rolled back:
  unsubscribe → external side-effect, not reversible programmatically.
                The rollback records this and instructs the user to re-subscribe manually.

Rollback safety rules:
  - Only actions with status="success" can be rolled back
  - Already rolled-back actions are skipped
  - Each rollback is itself logged in action_log
"""
from datetime import datetime
from sqlalchemy.orm import Session

from storage.models import ActionLog
from actions.logger import ActionLogger


def list_recent_actions(session: Session, limit: int = 20) -> list[ActionLog]:
    """Return recent successfully executed actions, most recent first."""
    return (
        session.query(ActionLog)
        .filter(
            ActionLog.status == "success",
            ActionLog.is_rolled_back == False,
            ActionLog.action_type.in_(["archive", "label", "unsubscribe"]),
        )
        .order_by(ActionLog.executed_at.desc())
        .limit(limit)
        .all()
    )


def rollback_action(
    session: Session,
    action_log_id: int,
    run_id: str,
    logger: ActionLogger,
    dry_run: bool = False,
) -> dict:
    """
    Attempt to roll back a single ActionLog entry.
    Returns {"success": bool, "message": str}
    """
    log_entry = session.get(ActionLog, action_log_id)
    if log_entry is None:
        return {"success": False, "message": f"Action log #{action_log_id} not found"}

    if log_entry.is_rolled_back:
        return {"success": False, "message": f"Action #{action_log_id} already rolled back"}

    if log_entry.status != "success":
        return {"success": False, "message": f"Cannot roll back action with status '{log_entry.status}'"}

    action_type = log_entry.action_type
    sender_email = log_entry.sender_email

    # Unsubscribe: cannot be undone programmatically
    if action_type == "unsubscribe":
        message = (
            f"Unsubscribe for {sender_email} cannot be reversed automatically. "
            "Visit the sender's website to re-subscribe manually."
        )
        logger.log(sender_email, "rollback_unsubscribe", "manual_required", detail=message)
        return {"success": False, "message": message}

    if dry_run:
        logger.log(sender_email, f"rollback_{action_type}", "dry_run",
                   detail=f"Would roll back action #{action_log_id}")
        return {"success": True, "message": f"[DRY-RUN] Would roll back {action_type} for {sender_email}"}

    try:
        from actions.gmail_actions import GmailActionsClient
        gmail = GmailActionsClient()
        result = _do_rollback(action_type, sender_email, log_entry, gmail)
    except Exception as exc:
        logger.log(sender_email, f"rollback_{action_type}", "failed", error=str(exc))
        return {"success": False, "message": f"Rollback failed: {exc}"}

    if result["success"]:
        log_entry.is_rolled_back = True
        log_entry.rolled_back_at = datetime.utcnow()
        session.commit()
        logger.log(sender_email, f"rollback_{action_type}", "success",
                   detail=result.get("detail", ""),
                   messages_affected=result.get("messages_affected", 0))
        return {"success": True, "message": result.get("detail", "Rollback successful")}
    else:
        logger.log(sender_email, f"rollback_{action_type}", "failed",
                   error=result.get("error", ""))
        return {"success": False, "message": result.get("error", "Rollback failed")}


def _do_rollback(action_type: str, sender_email: str, log_entry: ActionLog, gmail) -> dict:
    if action_type == "archive":
        # Re-add INBOX label to all messages from sender
        ids = gmail._get_message_ids(sender_email)
        if not ids:
            return {"success": True, "detail": "No messages to restore", "messages_affected": 0}
        count = gmail._batch_modify(ids, add_labels=["INBOX"])
        return {"success": True, "detail": f"Restored {count} message(s) to inbox", "messages_affected": count}

    elif action_type == "label":
        # Extract label name from the log detail or action_log
        detail = log_entry.detail or ""
        label_name = None
        if "Applied '" in detail:
            # detail format: "Applied 'newsletter' to 42 message(s)"
            try:
                label_name = detail.split("'")[1]
            except IndexError:
                pass
        if not label_name:
            return {"success": False, "error": "Cannot determine label name from log — remove label manually"}

        try:
            label_id = gmail.get_or_create_label(label_name)
        except Exception as exc:
            return {"success": False, "error": f"Could not find label '{label_name}': {exc}"}

        ids = gmail._get_message_ids(sender_email)
        if not ids:
            return {"success": True, "detail": "No messages found", "messages_affected": 0}
        count = gmail._batch_modify(ids, remove_labels=[label_id])
        return {"success": True, "detail": f"Removed label '{label_name}' from {count} message(s)", "messages_affected": count}

    return {"success": False, "error": f"Rollback not implemented for action type '{action_type}'"}
