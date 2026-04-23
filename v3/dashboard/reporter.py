"""
V3 Dashboard — weekly summary and observability reporting.

Reports are printed to the terminal and also saved to output/dashboard_<date>.txt.
Metrics come from three sources:
  - action_log table (what was executed, when, outcome)
  - sender_profiles table (learned preferences, automation coverage)
  - pending_decisions table (unreviewed queue depth)
"""
from datetime import datetime, timedelta
from pathlib import Path

import click
from sqlalchemy import func
from sqlalchemy.orm import Session

from storage.models import ActionLog, SenderProfile, PendingDecision, AutomationRule
from config.settings import settings


def print_dashboard(session: Session, weeks: int = 1) -> str:
    """
    Print weekly summary to terminal.
    Returns path to saved text report.
    """
    since = datetime.utcnow() - timedelta(weeks=weeks)
    now = datetime.utcnow()
    lines: list[str] = []

    def h(text: str, char: str = "─") -> None:
        lines.append(f"\n{char * 64}")
        lines.append(f"  {text}")
        lines.append(char * 64)

    def row(label: str, value) -> None:
        lines.append(f"  {label:<35} {value}")

    # ── Header ─────────────────────────────────────────────────────────────────
    lines.append("=" * 64)
    lines.append(f"  V3 INBOX MANAGER — DASHBOARD")
    lines.append(f"  Period: last {weeks} week{'s' if weeks > 1 else ''} ({since.strftime('%Y-%m-%d')} → {now.strftime('%Y-%m-%d')})")
    lines.append("=" * 64)

    # ── Action summary ─────────────────────────────────────────────────────────
    h("ACTIONS TAKEN")
    actions = (
        session.query(ActionLog.action_type, ActionLog.status, func.count(ActionLog.id).label("n"))
        .filter(ActionLog.executed_at >= since)
        .group_by(ActionLog.action_type, ActionLog.status)
        .all()
    )
    by_type: dict[str, dict[str, int]] = {}
    for a in actions:
        by_type.setdefault(a.action_type, {})[a.status] = a.n

    total_auto = sum(
        v.get("success", 0) for k, v in by_type.items()
        if k not in ("none", "skipped")
    )
    total_failed = sum(v.get("failed", 0) for v in by_type.values())
    total_msgs = (
        session.query(func.sum(ActionLog.messages_affected))
        .filter(ActionLog.executed_at >= since, ActionLog.status == "success")
        .scalar() or 0
    )

    row("Total actions executed", total_auto)
    row("Total messages affected", total_msgs)
    row("Failed actions", total_failed)
    lines.append("")
    for action_type, statuses in sorted(by_type.items()):
        if action_type in ("none",):
            continue
        parts = "  ".join(f"{s}: {n}" for s, n in statuses.items())
        row(f"  {action_type}", parts)

    # ── Automation coverage ────────────────────────────────────────────────────
    h("AUTOMATION COVERAGE")
    total_profiles = session.query(func.count(SenderProfile.sender_email)).scalar() or 0
    auto_enabled = session.query(func.count(SenderProfile.sender_email)).filter(
        SenderProfile.auto_approve_enabled == True
    ).scalar() or 0
    never_auto = session.query(func.count(SenderProfile.sender_email)).filter(
        SenderProfile.never_automate == True
    ).scalar() or 0
    avg_approval = session.query(func.avg(SenderProfile.approval_rate)).filter(
        SenderProfile.approval_rate.isnot(None)
    ).scalar()

    row("Sender profiles tracked", total_profiles)
    row("Senders with auto-approve enabled", f"{auto_enabled}  ({auto_enabled/max(total_profiles,1)*100:.0f}%)")
    row("Senders with never-automate set", never_auto)
    row("Avg user approval rate", f"{avg_approval:.0%}" if avg_approval else "n/a")

    # ── Pending queue ──────────────────────────────────────────────────────────
    h("PENDING REVIEW QUEUE")
    pending_count = session.query(func.count(PendingDecision.id)).filter(
        PendingDecision.user_decision == "pending",
        PendingDecision.is_expired == False,
    ).scalar() or 0
    oldest_pending = session.query(func.min(PendingDecision.created_at)).filter(
        PendingDecision.user_decision == "pending"
    ).scalar()

    row("Decisions waiting for review", pending_count)
    if oldest_pending:
        age = (now - oldest_pending).days
        row("Oldest pending decision", f"{age} days ago")
    if pending_count > 0:
        lines.append(f"\n  Run 'python v3_cli.py review' to process the queue.")

    # ── Rules ─────────────────────────────────────────────────────────────────
    h("ACTIVE RULES")
    rules = (
        session.query(AutomationRule)
        .filter(AutomationRule.enabled == True)
        .order_by(AutomationRule.trigger_count.desc())
        .limit(10)
        .all()
    )
    if rules:
        for r in rules:
            row(f"  [{r.priority}] {r.name}", f"triggered {r.trigger_count}x")
    else:
        lines.append("  No active rules.")

    # ── Top senders ────────────────────────────────────────────────────────────
    h("TOP SENDERS BY ACTIONS (last period)")
    top = (
        session.query(
            ActionLog.sender_email,
            func.count(ActionLog.id).label("n"),
            func.sum(ActionLog.messages_affected).label("msgs"),
        )
        .filter(ActionLog.executed_at >= since, ActionLog.status == "success")
        .group_by(ActionLog.sender_email)
        .order_by(func.count(ActionLog.id).desc())
        .limit(10)
        .all()
    )
    if top:
        for t in top:
            row(f"  {t.sender_email[:40]}", f"{t.n} action(s), {t.msgs or 0} msgs")
    else:
        lines.append("  No executed actions in this period.")

    # ── Footer ─────────────────────────────────────────────────────────────────
    lines.append(f"\n{'=' * 64}")
    lines.append(f"  Generated: {now.strftime('%Y-%m-%d %H:%M UTC')}")
    lines.append("=" * 64)

    output = "\n".join(lines)
    click.echo(output)

    # Save to file
    Path(settings.output_dir).mkdir(parents=True, exist_ok=True)
    path = f"{settings.output_dir}/dashboard_{now.strftime('%Y%m%d_%H%M%S')}.txt"
    Path(path).write_text(output, encoding="utf-8")
    click.echo(f"\n  Saved to {path}")
    return path
