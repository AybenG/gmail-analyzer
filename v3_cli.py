"""
V3 CLI entry point — semi-autonomous inbox manager.

Commands:
  sync      Incremental sync + auto-execute LOW-risk actions
  review    Review queued MEDIUM-risk decisions interactively
  dashboard Weekly summary and observability report
  rules     Manage automation rules (list, add, delete, toggle)
  rollback  Undo recent actions
  profiles  Inspect and manage sender profiles

Usage:
  python v3_cli.py sync
  python v3_cli.py sync --full --dry-run
  python v3_cli.py review
  python v3_cli.py dashboard
  python v3_cli.py rules list
  python v3_cli.py rules add
  python v3_cli.py rules delete 3
  python v3_cli.py rules toggle 3
  python v3_cli.py rollback
  python v3_cli.py profiles list
  python v3_cli.py profiles show user@example.com
"""
import os
import sys
from datetime import datetime

import click
from tqdm import tqdm

from config.settings import settings
from storage.database import init_db, get_session
from storage.models import Email
from fetcher.gmail_client import GmailClient
from fetcher.email_parser import parse_message
from reporter.report_builder import build_sender_aggregates
from reporter.output_formatter import write_json_report, write_markdown_report


# ── CLI group ─────────────────────────────────────────────────────────────────

@click.group()
def cli():
    """V3: Semi-autonomous Gmail inbox manager."""
    pass


# ══════════════════════════════════════════════════════════════════════════════
# sync
# ══════════════════════════════════════════════════════════════════════════════

@cli.command()
@click.option("--full", is_flag=True, help="Force full scan instead of incremental sync")
@click.option("--days", default=90, show_default=True, help="Days to scan on full sync")
@click.option("--top", default=100, show_default=True, help="Max senders to process")
@click.option("--dry-run", is_flag=True, help="Classify and decide but make no Gmail changes")
@click.option("--no-llm", is_flag=True, help="Use rule engine only, skip LLM calls")
def sync(full: bool, days: int, top: int, dry_run: bool, no_llm: bool):
    """
    Incremental sync: fetch new emails, classify, auto-execute LOW risk, queue MEDIUM risk.

    \b
    First run always does a full scan.
    Subsequent runs use Gmail History API to process only new arrivals.
    """
    _ensure_data_dir()
    init_db()
    session = get_session()

    run_id = datetime.utcnow().strftime("v3_%Y%m%d_%H%M%S")

    # ── Install default rules on first V3 run ─────────────────────────────────
    if settings.v3_enable_default_rules:
        from v3.rules.defaults import install_defaults
        n = install_defaults(session)
        if n:
            click.echo(f"[V3] Installed {n} default system rule(s).")

    # ── Determine sync mode ───────────────────────────────────────────────────
    from v3.sync.history_client import HistoryClient, load_sync_state, save_sync_state, record_sync_error
    sync_state = load_sync_state(session)
    new_message_ids: list[str] | None = None

    if not full and sync_state and sync_state.history_id:
        click.echo(f"[V3] Incremental sync from historyId {sync_state.history_id}...")
        try:
            hc = HistoryClient()
            new_message_ids = hc.get_new_message_ids(sync_state.history_id)
            if new_message_ids is None:
                click.echo("[V3] historyId expired — falling back to full scan.")
            elif len(new_message_ids) == 0:
                click.echo("[V3] No new messages since last sync.")
                # Still proceed: re-classify existing senders even with no new email
        except Exception as exc:
            click.echo(f"[V3] History API error: {exc} — falling back to full scan.")
            record_sync_error(session, str(exc))
            new_message_ids = None
    else:
        click.echo(f"[V3] Full scan mode — last {days} days.")

    # ── Fetch and store new emails ────────────────────────────────────────────
    new_history_id = None
    new_count = 0

    if new_message_ids is not None and len(new_message_ids) > 0:
        # Incremental: fetch only the new IDs
        click.echo(f"[V3] {len(new_message_ids)} new message(s) to fetch...")
        hc = HistoryClient()
        for msg_id in tqdm(new_message_ids, desc="Fetching new emails"):
            if session.get(Email, msg_id):
                continue
            try:
                raw = hc.fetch_message_metadata(msg_id)
                parsed = parse_message(raw)
                session.merge(Email(**parsed))
                new_count += 1
                if new_count % 100 == 0:
                    session.commit()
            except Exception as exc:
                click.echo(f"\n  [WARN] {msg_id}: {exc}")
        session.commit()
        click.echo(f"[V3] Stored {new_count} new email(s).")
        new_history_id = hc.get_current_history_id()

    elif new_message_ids is None:
        # Full scan fallback
        client = GmailClient()
        click.echo(f"[V3] Fetching message IDs for last {days} days...")
        all_ids = client.fetch_message_ids(days=days)
        click.echo(f"[V3] Found {len(all_ids)} messages.")
        for msg_id in tqdm(all_ids, desc="Fetching metadata"):
            if session.get(Email, msg_id):
                continue
            try:
                raw = client.fetch_message_metadata(msg_id)
                parsed = parse_message(raw)
                session.merge(Email(**parsed))
                new_count += 1
                if new_count % 200 == 0:
                    session.commit()
            except Exception as exc:
                click.echo(f"\n  [WARN] {msg_id}: {exc}")
        session.commit()
        click.echo(f"[V3] Stored {new_count} new email(s).")
        # Get fresh historyId after full scan
        try:
            from v3.sync.history_client import HistoryClient as HC
            new_history_id = HC().get_current_history_id()
        except Exception:
            pass

    # ── Build sender aggregates ───────────────────────────────────────────────
    click.echo(f"\n[V3] Analysing top {top} senders...")
    senders = build_sender_aggregates(session, top_n=top)

    if not senders:
        click.echo("[V3] No senders found.")
        return

    # ── Run automation cycle ──────────────────────────────────────────────────
    click.echo(f"[V3] Running automation cycle ({len(senders)} senders)...\n")
    from v3.automation.engine import run_cycle

    stats = run_cycle(session, senders, run_id=run_id, dry_run=dry_run)

    # ── Save historyId ────────────────────────────────────────────────────────
    if new_history_id:
        save_sync_state(session, new_history_id, emails_processed=new_count)
        click.echo(f"\n[V3] Saved sync checkpoint (historyId: {new_history_id})")

    # ── Write reports ─────────────────────────────────────────────────────────
    os.makedirs(settings.output_dir, exist_ok=True)
    write_json_report(senders, f"{settings.output_dir}/report.json")
    write_markdown_report(senders, f"{settings.output_dir}/report.md")

    # ── Summary ───────────────────────────────────────────────────────────────
    click.echo(f"\n{'=' * 56}")
    click.echo(f"  V3 SYNC COMPLETE  —  run {run_id}")
    click.echo(f"{'=' * 56}")
    click.echo(f"  Senders processed : {stats['total_senders']}")
    click.echo(f"  Auto-executed     : {stats['auto_executed']}")
    click.echo(click.style(f"  Queued for review : {stats['queued_for_review']}", fg="yellow"))
    click.echo(f"  Skipped (safe)    : {stats['protected_skipped']}")
    click.echo(f"  Rule matches      : {stats['rule_matched']}")
    if stats["queued_for_review"]:
        click.echo(click.style("\n  Run 'python v3_cli.py review' to process queued decisions.", fg="cyan"))


# ══════════════════════════════════════════════════════════════════════════════
# review
# ══════════════════════════════════════════════════════════════════════════════

@cli.command()
@click.option("--dry-run", is_flag=True, help="Show decisions without making Gmail changes")
def review(dry_run: bool):
    """Review MEDIUM-risk decisions queued by the last sync."""
    _ensure_data_dir()
    init_db()
    session = get_session()
    run_id = datetime.utcnow().strftime("v3_review_%Y%m%d_%H%M%S")

    from v3.feedback.reviewer import run_review
    run_review(session, run_id=run_id, dry_run=dry_run)


# ══════════════════════════════════════════════════════════════════════════════
# dashboard
# ══════════════════════════════════════════════════════════════════════════════

@cli.command()
@click.option("--weeks", default=1, show_default=True, help="Number of weeks to include")
def dashboard(weeks: int):
    """Show weekly summary: actions taken, automation coverage, pending queue."""
    _ensure_data_dir()
    init_db()
    session = get_session()

    from v3.dashboard.reporter import print_dashboard
    print_dashboard(session, weeks=weeks)


# ══════════════════════════════════════════════════════════════════════════════
# rules
# ══════════════════════════════════════════════════════════════════════════════

@cli.group()
def rules():
    """Manage automation rules."""
    pass


@rules.command("list")
def rules_list():
    """List all automation rules ordered by priority."""
    _ensure_data_dir()
    init_db()
    session = get_session()

    from v3.rules.engine import list_rules
    all_rules = list_rules(session)

    if not all_rules:
        click.echo("No rules configured.")
        return

    click.echo(f"\n{'ID':>4}  {'Pri':>4}  {'Enabled':>7}  {'By':>6}  {'Triggers':>8}  Name / Condition → Action")
    click.echo("─" * 80)
    for r in all_rules:
        enabled_str = click.style("YES", fg="green") if r.enabled else click.style(" no", fg="bright_black")
        click.echo(
            f"{r.id:>4}  {r.priority:>4}  {enabled_str:>7}  {r.created_by:>6}  "
            f"{(r.trigger_count or 0):>8}  "
            + click.style(r.name, bold=True)
            + f"\n        {r.condition_field} {r.condition_op} '{r.condition_value}' → {r.action}"
        )


@rules.command("add")
@click.option("--name", prompt="Rule name", help="Short descriptive name")
@click.option("--field", prompt="Condition field (sender_email|sender_domain|category|emails_30d|email_count)")
@click.option("--op", prompt="Operator (eq|contains|startswith|endswith|gte|lte|in)")
@click.option("--value", prompt="Condition value")
@click.option("--action", prompt="Action (archive|label:<name>|unsubscribe|skip|never_automate)")
@click.option("--priority", default=100, prompt="Priority (lower = higher priority)")
@click.option("--description", default="", prompt="Description (optional)", prompt_required=False)
def rules_add(name: str, field: str, op: str, value: str, action: str, priority: int, description: str):
    """Add a new automation rule interactively."""
    _ensure_data_dir()
    init_db()
    session = get_session()

    from v3.rules.engine import add_rule
    rule = add_rule(
        session, name=name, condition_field=field, condition_op=op,
        condition_value=value, action=action, priority=priority,
        description=description, created_by="user",
    )
    click.echo(click.style(f"\nRule #{rule.id} '{rule.name}' created.", fg="green"))


@rules.command("delete")
@click.argument("rule_id", type=int)
@click.confirmation_option(prompt="Are you sure you want to delete this rule?")
def rules_delete(rule_id: int):
    """Delete a rule by ID."""
    _ensure_data_dir()
    init_db()
    session = get_session()

    from v3.rules.engine import delete_rule
    if delete_rule(session, rule_id):
        click.echo(click.style(f"Rule #{rule_id} deleted.", fg="yellow"))
    else:
        click.echo(f"Rule #{rule_id} not found.", err=True)
        sys.exit(1)


@rules.command("toggle")
@click.argument("rule_id", type=int)
def rules_toggle(rule_id: int):
    """Enable or disable a rule by ID."""
    _ensure_data_dir()
    init_db()
    session = get_session()

    from v3.rules.engine import toggle_rule
    new_state = toggle_rule(session, rule_id)
    if new_state is None:
        click.echo(f"Rule #{rule_id} not found.", err=True)
        sys.exit(1)
    state_str = click.style("ENABLED", fg="green") if new_state else click.style("DISABLED", fg="bright_black")
    click.echo(f"Rule #{rule_id} is now {state_str}.")


# ══════════════════════════════════════════════════════════════════════════════
# rollback
# ══════════════════════════════════════════════════════════════════════════════

@cli.command()
@click.option("--action-id", type=int, default=None, help="Roll back a specific action log ID")
@click.option("--dry-run", is_flag=True, help="Show what would be rolled back without making changes")
@click.option("--limit", default=20, show_default=True, help="Number of recent actions to show")
def rollback(action_id: int | None, dry_run: bool, limit: int):
    """Undo recent actions (archive → restore to inbox, label → remove label)."""
    _ensure_data_dir()
    init_db()
    session = get_session()

    from v3.automation.rollback import list_recent_actions, rollback_action
    from actions.logger import ActionLogger

    run_id = datetime.utcnow().strftime("v3_rollback_%Y%m%d_%H%M%S")
    logger = ActionLogger(run_id=run_id, log_dir=settings.output_dir)

    if action_id:
        result = rollback_action(session, action_id, run_id, logger, dry_run)
        if result["success"]:
            click.echo(click.style(f"OK: {result['message']}", fg="green"))
        else:
            click.echo(click.style(f"FAIL: {result['message']}", fg="red"))
        logger.save()
        return

    # Show recent actions and let user pick
    recent = list_recent_actions(session, limit=limit)
    if not recent:
        click.echo("No rollback-eligible actions found.")
        return

    click.echo(f"\n{'ID':>6}  {'Date':>20}  {'Action':>12}  {'Sender'}")
    click.echo("─" * 70)
    for a in recent:
        click.echo(
            f"{a.id:>6}  {a.executed_at.strftime('%Y-%m-%d %H:%M'):>20}  "
            f"{a.action_type:>12}  {a.sender_email}"
        )

    click.echo()
    choice = click.prompt("Enter action ID to roll back (or 'q' to quit)", default="q")
    if choice.lower() in ("q", "quit", ""):
        return

    try:
        chosen_id = int(choice)
    except ValueError:
        click.echo("Invalid ID.", err=True)
        return

    result = rollback_action(session, chosen_id, run_id, logger, dry_run)
    if result["success"]:
        click.echo(click.style(f"\nOK: {result['message']}", fg="green"))
    else:
        click.echo(click.style(f"\nFAIL: {result['message']}", fg="red"))
    logger.save()


# ══════════════════════════════════════════════════════════════════════════════
# profiles
# ══════════════════════════════════════════════════════════════════════════════

@cli.group()
def profiles():
    """Inspect and manage learned sender profiles."""
    pass


@profiles.command("list")
@click.option("--limit", default=30, show_default=True)
@click.option("--auto-only", is_flag=True, help="Show only senders with auto-approve enabled")
def profiles_list(limit: int, auto_only: bool):
    """List learned sender profiles."""
    _ensure_data_dir()
    init_db()
    session = get_session()

    from storage.models import SenderProfile
    q = session.query(SenderProfile)
    if auto_only:
        q = q.filter(SenderProfile.auto_approve_enabled == True)
    profs = q.order_by(SenderProfile.total_actions.desc()).limit(limit).all()

    if not profs:
        click.echo("No sender profiles yet.")
        return

    click.echo(f"\n{'Sender':<40} {'Category':<22} {'Auto':>4} {'Never':>5} {'Actions':>7} {'Rate':>5}")
    click.echo("─" * 85)
    for p in profs:
        auto_str = click.style("YES", fg="green") if p.auto_approve_enabled else " no"
        never_str = click.style(" YES", fg="red") if p.never_automate else "  no"
        rate = f"{p.approval_rate:.0%}" if p.approval_rate is not None else "  —"
        click.echo(
            f"{p.sender_email[:39]:<40} {(p.latest_category or '—'):<22} "
            f"{auto_str:>4} {never_str:>5} {(p.total_actions or 0):>7} {rate:>5}"
        )


@profiles.command("show")
@click.argument("sender_email")
def profiles_show(sender_email: str):
    """Show detailed profile for a specific sender."""
    _ensure_data_dir()
    init_db()
    session = get_session()

    from storage.models import SenderProfile
    p = session.get(SenderProfile, sender_email.lower())
    if p is None:
        click.echo(f"No profile found for '{sender_email}'.")
        return

    click.echo(f"\n{'─' * 56}")
    click.echo(f"  Profile: {p.sender_email}")
    click.echo(f"{'─' * 56}")
    click.echo(f"  Name            : {p.sender_name or '—'}")
    click.echo(f"  Domain          : {p.sender_domain or '—'}")
    click.echo(f"  Category        : {p.latest_category or '—'}  (confidence: {p.latest_confidence:.0%})" if p.latest_confidence else f"  Category        : {p.latest_category or '—'}")
    click.echo(f"  Classified      : {p.classification_count}x  (consistent: {p.consistent_category})")
    click.echo(f"  First seen      : {p.first_seen.strftime('%Y-%m-%d') if p.first_seen else '—'}")
    click.echo(f"  Last seen       : {p.last_seen.strftime('%Y-%m-%d') if p.last_seen else '—'}")
    click.echo(f"  Total actions   : {p.total_actions}  (auto: {p.auto_actions})")
    click.echo(f"  Last action     : {p.last_action_type or '—'} / {p.last_action_status or '—'}")
    click.echo(f"  User approved   : {p.user_approved_count}")
    click.echo(f"  User rejected   : {p.user_rejected_count}")
    click.echo(f"  Approval rate   : {p.approval_rate:.0%}" if p.approval_rate is not None else "  Approval rate   : n/a")
    click.echo(click.style(f"  Auto-approve    : {p.auto_approve_enabled}", fg="green" if p.auto_approve_enabled else "white"))
    click.echo(click.style(f"  Never automate  : {p.never_automate}", fg="red" if p.never_automate else "white"))
    if p.user_note:
        click.echo(f"  Note            : {p.user_note}")


@profiles.command("never")
@click.argument("sender_email")
def profiles_never(sender_email: str):
    """Set 'never automate' on a sender — they will always be skipped."""
    _ensure_data_dir()
    init_db()
    session = get_session()

    from v3.memory.sender_profile import get_or_create, set_never_automate
    get_or_create(session, sender_email.lower())
    set_never_automate(session, sender_email.lower(), True)
    click.echo(click.style(f"'{sender_email}' will never be automated.", fg="yellow"))


@profiles.command("note")
@click.argument("sender_email")
@click.argument("note")
def profiles_note(sender_email: str, note: str):
    """Add a personal note to a sender profile."""
    _ensure_data_dir()
    init_db()
    session = get_session()

    from v3.memory.sender_profile import get_or_create, add_note
    get_or_create(session, sender_email.lower())
    add_note(session, sender_email.lower(), note)
    click.echo(f"Note saved for '{sender_email}'.")


# ── Utilities ──────────────────────────────────────────────────────────────────

def _ensure_data_dir() -> None:
    os.makedirs("data", exist_ok=True)
    os.makedirs(settings.output_dir, exist_ok=True)


if __name__ == "__main__":
    cli()
