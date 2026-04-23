"""
V3 Feedback Reviewer — interactive CLI review of MEDIUM-risk pending decisions.

Users see each queued decision and choose:
  [A] Approve  → execute the action now + update sender profile (may enable future auto-approve)
  [S] Skip     → leave pending for the next session
  [R] Reject   → cancel this action + update profile (may prevent future auto-approvals)
  [N] Never    → reject + set never_automate on this sender
  [Q] Quit     → stop reviewing, leave remaining pending

After N approvals of the same action type with 0 rejections, V3 automatically
sets auto_approve_enabled=True on the sender profile so future same-action
decisions go to LOW risk without asking.
"""
from datetime import datetime

import click
from sqlalchemy.orm import Session

from storage.models import PendingDecision, SenderProfile
from v3.memory import sender_profile as memory
from actions.logger import ActionLogger
from config.settings import settings

_RISK_COLOR = {"low": "green", "medium": "yellow", "high": "red"}


def run_review(session: Session, run_id: str, dry_run: bool = False) -> dict:
    """
    Interactive review of all pending decisions.
    Returns summary dict.
    """
    pending = (
        session.query(PendingDecision)
        .filter(
            PendingDecision.user_decision == "pending",
            PendingDecision.is_expired == False,
        )
        .order_by(PendingDecision.created_at)
        .all()
    )

    if not pending:
        click.echo("\nNo pending decisions to review. Inbox is up to date.")
        return {"reviewed": 0, "approved": 0, "rejected": 0, "skipped": 0}

    logger = ActionLogger(run_id=run_id, log_dir=settings.output_dir)
    stats = {"reviewed": 0, "approved": 0, "rejected": 0, "skipped": 0}

    click.echo(f"\n{'=' * 64}")
    click.echo(f"  PENDING REVIEW  —  {len(pending)} decision(s) queued")
    click.echo(f"{'=' * 64}\n")

    if dry_run:
        click.echo("  DRY-RUN mode: decisions will be recorded but no Gmail changes.\n")

    gmail = None
    if not dry_run:
        from actions.gmail_actions import GmailActionsClient
        gmail = GmailActionsClient()

    for i, decision in enumerate(pending, 1):
        click.echo(f"{'─' * 64}")
        _print_decision(i, len(pending), decision)

        choice = _ask_choice()
        stats["reviewed"] += 1

        if choice == "quit":
            click.echo("\nStopping review. Remaining decisions stay pending.")
            break

        elif choice == "approve":
            _execute_decision(decision, gmail, logger, dry_run)
            decision.user_decision = "approved"
            decision.reviewed_at = datetime.utcnow()
            session.commit()
            memory.record_user_feedback(session, decision.sender_email, approved=True,
                                        action_type=decision.proposed_action)
            stats["approved"] += 1
            click.echo(f"  Approved and executed.")

            # Show if auto-approve was enabled
            profile = session.get(SenderProfile, decision.sender_email)
            if profile and profile.auto_approve_enabled:
                click.echo(
                    click.style(
                        f"  Learned: '{decision.sender_email}' will be auto-handled in future runs.",
                        fg="green",
                    )
                )

        elif choice == "reject":
            decision.user_decision = "rejected"
            decision.reviewed_at = datetime.utcnow()
            session.commit()
            memory.record_user_feedback(session, decision.sender_email, approved=False,
                                        action_type=decision.proposed_action)
            logger.log(decision.sender_email, decision.proposed_action, "rejected_by_user")
            stats["rejected"] += 1
            click.echo("  Rejected. V3 will not propose this again for this sender soon.")

        elif choice == "never":
            decision.user_decision = "rejected"
            decision.reviewed_at = datetime.utcnow()
            session.commit()
            memory.set_never_automate(session, decision.sender_email, True)
            memory.record_user_feedback(session, decision.sender_email, approved=False,
                                        action_type=decision.proposed_action)
            logger.log(decision.sender_email, decision.proposed_action, "never_automate_set",
                       detail="User set never_automate on this sender")
            stats["rejected"] += 1
            click.echo(
                click.style(f"  Set: '{decision.sender_email}' will never be automated.", fg="yellow")
            )

        else:  # skip
            stats["skipped"] += 1
            click.echo("  Skipped — will appear again next review session.")

    log_path = logger.save()
    click.echo(f"\n{'=' * 64}")
    click.echo(f"  Review complete. Approved: {stats['approved']}  Rejected: {stats['rejected']}  Skipped: {stats['skipped']}")
    click.echo(f"  Audit log: {log_path}")
    return stats


def _print_decision(idx: int, total: int, d: PendingDecision) -> None:
    age_days = (datetime.utcnow() - d.created_at).days if d.created_at else 0
    click.echo(
        f"[{idx}/{total}]  " + click.style(d.sender_email, bold=True)
        + f"   ({d.category})   queued {age_days}d ago"
    )
    click.echo(
        f"  Action    : "
        + click.style(d.proposed_action.upper(), bold=True)
        + (f" → label: {d.label_name}" if d.label_name else "")
        + (f"   [{d.unsubscribe_method}]" if d.unsubscribe_method and d.unsubscribe_method != "none" else "")
    )
    click.echo(f"  Confidence: {d.action_confidence:.0%}" if d.action_confidence else "")
    click.echo(f"  Reason    : {d.reason}")
    click.echo(click.style(f"  Why queued: {d.risk_explanation}", fg="yellow"))
    if d.unsubscribe_url:
        click.echo(f"  Unsub URL : {d.unsubscribe_url[:80]}")


def _ask_choice() -> str:
    click.echo("\n  [A]pprove  [S]kip  [R]eject  [N]ever automate  [Q]uit")
    while True:
        c = click.prompt("  Choice", default="s").strip().lower()
        if c in ("a", "approve"):
            return "approve"
        if c in ("s", "skip"):
            return "skip"
        if c in ("r", "reject"):
            return "reject"
        if c in ("n", "never"):
            return "never"
        if c in ("q", "quit"):
            return "quit"
        click.echo("  Please enter a, s, r, n, or q")


def _execute_decision(decision: PendingDecision, gmail, logger: ActionLogger, dry_run: bool) -> None:
    if dry_run:
        logger.log(decision.sender_email, decision.proposed_action, "dry_run",
                   detail=f"Dry-run: would execute {decision.proposed_action}")
        return

    sender_dict = {
        "sender_email": decision.sender_email,
        "label_name": decision.label_name,
        "unsubscribe_method": decision.unsubscribe_method,
        "unsubscribe_url": decision.unsubscribe_url,
        "unsubscribe_mailto": None,
    }

    from v3.automation.engine import _execute
    result = _execute(decision.sender_email, decision.proposed_action, sender_dict, gmail)
    status = "success" if result.get("success") else "failed"
    logger.log(
        decision.sender_email, decision.proposed_action, status,
        detail=result.get("detail", ""),
        error=result.get("error", ""),
        messages_affected=result.get("messages_affected", 0),
    )
