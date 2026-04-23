"""
V3 Automation Engine — the core decision + execution loop.

Pipeline for each sender:
  1. Check rule engine (deterministic, highest priority)
  2. Get sender profile from memory
  3. Classify (rules + LLM, reusing V2 classifier)
  4. Enrich with unsubscribe data
  5. Run V2 decision engine to get proposed action
  6. Classify risk (LOW / MEDIUM / HIGH)
  7. Dispatch:
       LOW  → execute immediately, update profile, log
       MEDIUM → store as PendingDecision, log
       HIGH → log only, no Gmail call

Returns a RunSummary dict with full statistics for the dashboard.
"""
from datetime import datetime
from typing import Callable

from sqlalchemy.orm import Session

from config.settings import settings
from storage.models import Email, PendingDecision, SenderProfile
from classifier.rule_engine import classify_by_rules
from classifier.llm_classifier import classify_with_llm
from actions.decision import decide_action
from actions.unsubscribe import parse_list_unsubscribe
from v3.rules.engine import match_rules, rule_action_to_decision
from v3.automation.risk_classifier import classify_risk
from v3.memory import sender_profile as memory
from actions.logger import ActionLogger

import click


def run_cycle(
    session: Session,
    senders: list[dict],
    run_id: str,
    dry_run: bool = False,
    echo: Callable[[str], None] = click.echo,
) -> dict:
    """
    Process a list of sender aggregate dicts through the full V3 pipeline.
    Returns a summary dict.
    """
    from actions.gmail_actions import GmailActionsClient

    logger = ActionLogger(run_id=run_id, log_dir=settings.output_dir)
    gmail = None if dry_run else GmailActionsClient()

    stats = {
        "run_id": run_id,
        "total_senders": len(senders),
        "auto_executed": 0,
        "queued_for_review": 0,
        "protected_skipped": 0,
        "rule_matched": 0,
        "dry_run": dry_run,
    }

    for sender in senders:
        result = _process_sender(session, sender, run_id, gmail, logger, dry_run, echo)
        stats["auto_executed"] += result.get("auto_executed", 0)
        stats["queued_for_review"] += result.get("queued", 0)
        stats["protected_skipped"] += result.get("skipped", 0)
        stats["rule_matched"] += result.get("rule_matched", 0)

    log_path = logger.save()
    stats["log_path"] = log_path
    stats["logger_summary"] = logger.summary()
    return stats


def _process_sender(
    session: Session,
    sender: dict,
    run_id: str,
    gmail,
    logger: ActionLogger,
    dry_run: bool,
    echo: Callable,
) -> dict:
    email = sender["sender_email"]
    result = {"auto_executed": 0, "queued": 0, "skipped": 0, "rule_matched": 0}

    # ── 1. Load / create sender profile ───────────────────────────────────────
    profile = memory.get_or_create(
        session, email,
        sender_name=sender.get("sender_name", ""),
        sender_domain=sender.get("sender_domain", ""),
    )

    # ── 2. Check rule engine ──────────────────────────────────────────────────
    matched_rule = match_rules(session, sender)

    # ── 3. Classify if no definitive rule ────────────────────────────────────
    if matched_rule and matched_rule.action in ("skip", "never_automate"):
        if matched_rule.action == "never_automate":
            memory.set_never_automate(session, email, True)
        logger.log(email, "skip", "skipped",
                   detail=f"Rule '{matched_rule.name}' → skip",
                   rule=matched_rule.name)
        result["skipped"] += 1
        return result

    subjects = sender.pop("subjects", []) if "subjects" in sender else []
    snippets = sender.pop("snippets", []) if "snippets" in sender else []

    if sender.get("category") is None:
        rule_result = classify_by_rules(sender, subjects)
        if rule_result and rule_result["confidence"] >= settings.llm_confidence_threshold:
            classification = rule_result
        else:
            llm_result = classify_with_llm(sender, subjects, snippets)
            if rule_result and rule_result["confidence"] > llm_result.get("confidence", 0):
                classification = rule_result
                classification["classification_source"] = "rules+llm"
            else:
                classification = llm_result
        sender.update(classification)

    category = sender.get("category", "unknown")
    confidence = float(sender.get("confidence") or 0.0)

    # ── 4. Update sender profile with classification ───────────────────────────
    memory.update_after_classification(
        session, email, category, confidence,
        emails_30d=sender.get("emails_30d", 0),
        emails_90d=sender.get("email_count", 0),
    )

    # ── 5. Determine action ───────────────────────────────────────────────────
    if matched_rule:
        action_type, label_name = rule_action_to_decision(matched_rule.action)
        result["rule_matched"] += 1
        action_source = f"rule:{matched_rule.name}"
        # Enrich sender with unsubscribe data (needed for unsubscribe action)
        _enrich_unsubscribe(sender)
        if label_name:
            sender["label_name"] = label_name
        sender["recommended_action"] = action_type
        reason = f"Rule '{matched_rule.name}' matched: {matched_rule.description or matched_rule.action}"
    else:
        _enrich_unsubscribe(sender)
        rec = decide_action(sender)
        sender.update(rec)
        action_type = rec.get("recommended_action", "none")
        label_name = rec.get("label_name")
        reason = rec.get("reason", "")
        action_source = "decision_engine"

    if action_type in ("none", "ignore"):
        logger.log(email, "none", "skipped", detail=reason)
        result["skipped"] += 1
        return result

    # ── 6. Classify risk ─────────────────────────────────────────────────────
    profile_fresh = session.get(SenderProfile, email)
    risk, risk_explanation = classify_risk(
        category=category,
        confidence=confidence,
        action=action_type,
        profile=profile_fresh,
        rule=matched_rule,
    )
    sender["v3_risk_level"] = risk
    sender["v3_risk_explanation"] = risk_explanation

    # ── 7. Dispatch ───────────────────────────────────────────────────────────
    if risk == "high":
        logger.log(email, action_type, "skipped_high_risk",
                   detail=risk_explanation, rule=matched_rule.name if matched_rule else "")
        result["skipped"] += 1
        echo(f"  SKIP  [{risk.upper()}] {email}  — {risk_explanation[:70]}")
        return result

    if risk == "medium":
        _queue_pending(session, sender, run_id, action_type, label_name,
                       reason, risk_explanation, matched_rule, confidence)
        logger.log(email, action_type, "queued",
                   detail=f"Queued for review: {reason[:100]}")
        result["queued"] += 1
        echo(f"  QUEUE [{risk.upper()}] {email}  — queued for review")
        return result

    # LOW risk — auto-execute
    if dry_run:
        logger.log(email, action_type, "dry_run",
                   detail=f"Would {action_type}: {reason[:100]}",
                   rule=matched_rule.name if matched_rule else "")
        echo(f"  DRY   [LOW] {email}  → {action_type}")
        result["auto_executed"] += 1
        return result

    exec_result = _execute(email, action_type, sender, gmail)
    status = "success" if exec_result.get("success") else "failed"
    logger.log(
        email, action_type, status,
        detail=exec_result.get("detail", ""),
        error=exec_result.get("error", ""),
        messages_affected=exec_result.get("messages_affected", 0),
        rule=matched_rule.name if matched_rule else action_source,
        risk_explanation=risk_explanation,
    )
    memory.record_action(session, email, action_type, status, was_auto=True)

    if exec_result.get("success"):
        n = exec_result.get("messages_affected", 0)
        echo(f"  AUTO  [LOW] {email}  → {action_type}  ({n} msg{'s' if n != 1 else ''})")
        result["auto_executed"] += 1
    else:
        echo(f"  FAIL  [LOW] {email}  → {action_type}  {exec_result.get('error', '')}")

    return result


# ── Helpers ────────────────────────────────────────────────────────────────────

def _enrich_unsubscribe(sender: dict) -> None:
    parsed = parse_list_unsubscribe(
        sender.get("list_unsubscribe", ""),
        sender.get("list_unsubscribe_post", ""),
    )
    sender.setdefault("unsubscribe_method", parsed["method"])
    sender.setdefault("unsubscribe_url", parsed["url"])
    sender.setdefault("unsubscribe_mailto", parsed["mailto"])


def _queue_pending(
    session: Session,
    sender: dict,
    run_id: str,
    action_type: str,
    label_name: str | None,
    reason: str,
    risk_explanation: str,
    matched_rule,
    confidence: float,
) -> None:
    pending = PendingDecision(
        run_id=run_id,
        sender_email=sender["sender_email"],
        category=sender.get("category"),
        proposed_action=action_type,
        risk_level="medium",
        reason=reason[:500],
        risk_explanation=risk_explanation[:500],
        rule_matched=matched_rule.name if matched_rule else None,
        action_confidence=confidence,
        label_name=label_name,
        unsubscribe_url=sender.get("unsubscribe_url"),
        unsubscribe_method=sender.get("unsubscribe_method"),
        user_decision="pending",
    )
    session.add(pending)
    session.commit()


def _execute(email: str, action_type: str, sender: dict, gmail) -> dict:
    if action_type == "archive":
        return gmail.archive_sender_emails(email)

    elif action_type == "label":
        label_name = sender.get("label_name") or "low-priority"
        return gmail.apply_label_to_sender(email, label_name)

    elif action_type == "unsubscribe":
        from actions.unsubscribe import execute_one_click_unsubscribe
        import webbrowser
        method = sender.get("unsubscribe_method", "none")
        url = sender.get("unsubscribe_url")
        mailto = sender.get("unsubscribe_mailto")

        if method == "one_click" and url:
            result = execute_one_click_unsubscribe(url)
            result["detail"] = f"One-click POST → {url}"
            return result
        elif method == "http" and url:
            webbrowser.open(url)
            return {"success": True, "detail": f"Opened browser: {url}", "messages_affected": 0}
        elif method == "mailto" and mailto:
            return {"success": False, "error": f"Manual mailto required: {mailto}", "messages_affected": 0}
        return {"success": False, "error": "No valid unsubscribe method", "messages_affected": 0}

    return {"success": False, "error": f"Unknown action: {action_type}", "messages_affected": 0}
