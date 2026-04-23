import os
import webbrowser
from datetime import datetime

import click
from tqdm import tqdm

from config.settings import settings
from fetcher.gmail_client import GmailClient
from fetcher.email_parser import parse_message
from storage.database import init_db, get_session
from storage.models import Email
from classifier.rule_engine import classify_by_rules
from classifier.llm_classifier import classify_with_llm
from reporter.report_builder import build_sender_aggregates
from reporter.output_formatter import write_json_report, write_markdown_report


@click.command()
@click.option("--days", default=90, show_default=True, help="Days of email history to analyze")
@click.option("--top", default=50, show_default=True, help="Number of top senders to report")
@click.option("--skip-fetch", is_flag=True, help="Skip Gmail fetch, use existing DB data")
@click.option("--no-llm", is_flag=True, help="Use rule engine only, no LLM calls")
@click.option("--v2", "v2_mode", is_flag=True, help="Enable V2: generate action recommendations and execute approved actions")
@click.option("--dry-run", is_flag=True, help="V2: show what would be done without modifying Gmail")
def analyze(days: int, top: int, skip_fetch: bool, no_llm: bool, v2_mode: bool, dry_run: bool):
    """Gmail Inbox Analyzer.

    \b
    V1 (default): read-only analysis and classification report.
    V2 (--v2):    adds safe action recommendations with explicit approval.
    """
    if dry_run and not v2_mode:
        raise click.UsageError("--dry-run requires --v2")

    init_db()
    session = get_session()

    # ── Step 1: Fetch emails ──────────────────────────────────────────────────
    if not skip_fetch:
        client = GmailClient()
        click.echo(f"Fetching message IDs for last {days} days...")
        message_ids = client.fetch_message_ids(days=days)
        click.echo(f"Found {len(message_ids)} messages. Fetching metadata...")

        new_count = 0
        for msg_id in tqdm(message_ids, desc="Fetching metadata"):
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
                click.echo(f"\n  [WARN] Failed to fetch {msg_id}: {exc}")

        session.commit()
        click.echo(f"Stored {new_count} new emails.")
    else:
        click.echo("Skipping fetch — using existing database.")

    # ── Step 2: Build sender aggregates ──────────────────────────────────────
    click.echo(f"\nBuilding top {top} sender aggregates...")
    senders = build_sender_aggregates(session, top_n=top)
    click.echo(f"Found {len(senders)} senders to classify.")

    # ── Step 3: Classify senders ──────────────────────────────────────────────
    click.echo("\nClassifying senders...")
    for sender in tqdm(senders, desc="Classifying"):
        subjects = sender.pop("subjects", [])
        snippets = sender.pop("snippets", [])

        rule_result = classify_by_rules(sender, subjects)

        if rule_result and rule_result["confidence"] >= settings.llm_confidence_threshold:
            result = rule_result
        elif no_llm:
            result = rule_result or {
                "category": "unknown",
                "confidence": 0.0,
                "is_low_value": False,
                "classification_source": "rules",
                "explanation": "No rule matched and LLM is disabled.",
            }
        else:
            llm_result = classify_with_llm(sender, subjects, snippets)
            if rule_result and rule_result["confidence"] > llm_result.get("confidence", 0):
                result = rule_result
                result["classification_source"] = "rules+llm"
            else:
                result = llm_result

        sender.update(result)

    # ── Step 4: V2 — action recommendations ──────────────────────────────────
    if v2_mode:
        _run_v2(senders, dry_run)

    # ── Step 5: Write reports ─────────────────────────────────────────────────
    os.makedirs(settings.output_dir, exist_ok=True)
    json_path = f"{settings.output_dir}/report.json"
    md_path = f"{settings.output_dir}/report.md"

    write_json_report(senders, path=json_path)
    write_markdown_report(senders, path=md_path)

    click.echo(f"\nReports saved to '{settings.output_dir}/'")
    click.echo(f"  {json_path}")
    click.echo(f"  {md_path}")


# ── V2 pipeline ────────────────────────────────────────────────────────────────

def _run_v2(senders: list[dict], dry_run: bool) -> None:
    from actions.decision import decide_action
    from actions.unsubscribe import parse_list_unsubscribe
    from actions.approval import run_approval_flow
    from actions.logger import ActionLogger

    run_id = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    logger = ActionLogger(run_id=run_id, log_dir=settings.output_dir)

    if dry_run:
        click.echo("\n[V2] DRY-RUN mode — no Gmail modifications will be made.")

    click.echo("\n[V2] Generating action recommendations...")

    # Enrich each sender with parsed unsubscribe data, then decide action.
    for sender in senders:
        parsed = parse_list_unsubscribe(
            sender.get("list_unsubscribe", ""),
            sender.get("list_unsubscribe_post", ""),
        )
        sender["unsubscribe_method"] = parsed["method"]
        sender["unsubscribe_url"] = parsed["url"]
        sender["unsubscribe_mailto"] = parsed["mailto"]

        rec = decide_action(sender)
        sender.update(rec)

    actionable = [s for s in senders if s.get("recommended_action") not in ("none", "ignore", None)]
    skipped_protected = [s for s in senders if s.get("recommended_action") == "none"]

    click.echo(f"[V2] {len(actionable)} actionable  |  {len(skipped_protected)} protected/skipped")

    if not actionable:
        click.echo("[V2] Nothing to act on.")
        return

    # Build plain recommendation dicts for the approval flow.
    recommendations = [
        {k: s.get(k) for k in (
            "sender_email", "category", "recommended_action", "action_confidence",
            "risk_level", "reason", "requires_confirmation",
            "label_name", "unsubscribe_url", "unsubscribe_mailto", "unsubscribe_method",
        )}
        for s in senders
    ]
    # approval.py expects a "sender" key, not "sender_email"
    for r in recommendations:
        r["sender"] = r.pop("sender_email")

    approved = run_approval_flow(recommendations)

    if not approved:
        click.echo("\n[V2] No actions approved. Inbox unchanged.")
        _save_log(logger)
        return

    click.echo(f"\n[V2] Executing {len(approved)} approved action(s)...")

    if dry_run:
        for rec in approved:
            click.echo(f"  [DRY-RUN] Would {rec['recommended_action']} — {rec['sender']}")
            logger.log(rec["sender"], rec["recommended_action"], "dry_run",
                       detail=f"Dry-run: {rec['reason']}")
    else:
        from actions.gmail_actions import GmailActionsClient
        client = GmailActionsClient()
        for rec in approved:
            _execute_action(rec, client, logger)

    _save_log(logger)


def _execute_action(rec: dict, client, logger) -> None:
    sender = rec["sender"]
    action = rec["recommended_action"]

    try:
        if action == "unsubscribe":
            _do_unsubscribe(rec, client, logger)

        elif action == "archive":
            result = client.archive_sender_emails(sender)
            status = "success" if result["success"] else "failed"
            logger.log(
                sender, "archive", status,
                detail=f"Archived {result.get('messages_affected', 0)} message(s)",
                error=result.get("error", ""),
                messages_affected=result.get("messages_affected", 0),
            )
            _echo_result(action, sender, result)

        elif action == "label":
            label_name = rec.get("label_name") or "low-priority"
            result = client.apply_label_to_sender(sender, label_name)
            status = "success" if result["success"] else "failed"
            logger.log(
                sender, "label", status,
                detail=f"Applied '{label_name}' to {result.get('messages_affected', 0)} message(s)",
                error=result.get("error", ""),
                messages_affected=result.get("messages_affected", 0),
            )
            _echo_result(action, sender, result)

    except Exception as exc:
        logger.log(sender, action, "failed", error=str(exc))
        click.echo(f"  ERROR [{action}] {sender}: {exc}")


def _do_unsubscribe(rec: dict, client, logger) -> None:
    from actions.unsubscribe import execute_one_click_unsubscribe

    sender = rec["sender"]
    method = rec.get("unsubscribe_method", "none")
    url = rec.get("unsubscribe_url")
    mailto = rec.get("unsubscribe_mailto")

    if method == "one_click" and url:
        result = execute_one_click_unsubscribe(url)
        status = "success" if result["success"] else "failed"
        logger.log(sender, "unsubscribe", status,
                   detail=f"One-click POST → {url}",
                   error=result.get("error") or "")
        if result["success"]:
            click.echo(f"  OK  unsubscribe (one-click) — {sender}")
        else:
            click.echo(f"  FAIL unsubscribe (one-click) — {sender}: {result.get('error')}")

    elif method == "http" and url:
        # Open in browser — user confirms on the web page.
        webbrowser.open(url)
        logger.log(sender, "unsubscribe", "pending",
                   detail=f"Opened browser: {url}")
        click.echo(f"  BROWSER unsubscribe — {sender}  (opened: {url[:60]})")

    elif method == "mailto" and mailto:
        # Cannot auto-send email without gmail.send scope; show to user.
        click.echo(f"  MANUAL unsubscribe needed — send email to: {mailto}")
        logger.log(sender, "unsubscribe", "pending",
                   detail=f"Manual mailto required: {mailto}")

    else:
        logger.log(sender, "unsubscribe", "skipped",
                   detail="No valid unsubscribe method available")
        click.echo(f"  SKIP unsubscribe — {sender} (no valid method)")


def _echo_result(action: str, sender: str, result: dict) -> None:
    if result.get("success"):
        n = result.get("messages_affected", 0)
        click.echo(f"  OK  {action} — {sender}  ({n} message(s))")
    else:
        click.echo(f"  FAIL {action} — {sender}: {result.get('error')}")


def _save_log(logger) -> None:
    log_path = logger.save()
    summary = logger.summary()
    click.echo(f"\n[V2] Audit log: {log_path}")
    click.echo(f"[V2] Summary : {summary}")


if __name__ == "__main__":
    analyze()
