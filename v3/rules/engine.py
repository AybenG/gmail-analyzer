"""
Rule engine — evaluates AutomationRules against a sender dict.

Rules are evaluated in ascending priority order (lower number = higher priority).
The first matching rule wins. User-created rules always take priority over system
rules at the same priority level by convention (system rules use priority >= 500).

Rule evaluation is entirely deterministic — no LLM involved.
If a rule matches, its action is returned and the automation engine skips the
LLM classification step for that sender.
"""
from datetime import datetime
from sqlalchemy.orm import Session
from storage.models import AutomationRule


# ── Matching ───────────────────────────────────────────────────────────────────

def match_rules(session: Session, sender: dict) -> AutomationRule | None:
    """
    Find the first enabled rule that matches sender.
    Updates trigger_count and last_triggered on match.
    """
    rules = (
        session.query(AutomationRule)
        .filter(AutomationRule.enabled == True)
        .order_by(AutomationRule.priority)
        .all()
    )
    for rule in rules:
        if _evaluate(rule, sender):
            rule.trigger_count = (rule.trigger_count or 0) + 1
            rule.last_triggered = datetime.utcnow()
            session.commit()
            return rule
    return None


def _evaluate(rule: AutomationRule, sender: dict) -> bool:
    field = rule.condition_field
    op = rule.condition_op
    raw_value = rule.condition_value

    # Resolve the actual value from the sender dict
    if field == "sender_email":
        actual = sender.get("sender_email", "").lower()
    elif field == "sender_domain":
        actual = sender.get("sender_domain", "").lower()
    elif field == "category":
        actual = sender.get("category", "").lower()
    elif field == "emails_30d":
        actual = int(sender.get("emails_30d", 0))
    elif field == "email_count":
        actual = int(sender.get("email_count", 0))
    else:
        return False

    try:
        if op == "eq":
            return str(actual) == raw_value.lower()
        elif op == "contains":
            return raw_value.lower() in str(actual).lower()
        elif op == "startswith":
            return str(actual).lower().startswith(raw_value.lower())
        elif op == "endswith":
            return str(actual).lower().endswith(raw_value.lower())
        elif op == "gte":
            return float(actual) >= float(raw_value)
        elif op == "lte":
            return float(actual) <= float(raw_value)
        elif op == "gt":
            return float(actual) > float(raw_value)
        elif op == "lt":
            return float(actual) < float(raw_value)
        elif op == "in":
            values = {v.strip().lower() for v in raw_value.split(",")}
            return str(actual).lower() in values
    except (ValueError, TypeError):
        return False

    return False


# ── CRUD ──────────────────────────────────────────────────────────────────────

def add_rule(
    session: Session,
    name: str,
    condition_field: str,
    condition_op: str,
    condition_value: str,
    action: str,
    priority: int = 100,
    description: str = "",
    created_by: str = "user",
) -> AutomationRule:
    rule = AutomationRule(
        name=name,
        description=description,
        condition_field=condition_field,
        condition_op=condition_op,
        condition_value=condition_value,
        action=action,
        priority=priority,
        created_by=created_by,
        enabled=True,
    )
    session.add(rule)
    session.commit()
    return rule


def list_rules(session: Session) -> list[AutomationRule]:
    return (
        session.query(AutomationRule)
        .order_by(AutomationRule.priority, AutomationRule.id)
        .all()
    )


def toggle_rule(session: Session, rule_id: int) -> bool | None:
    """Toggle enabled flag. Returns new state or None if not found."""
    rule = session.get(AutomationRule, rule_id)
    if rule is None:
        return None
    rule.enabled = not rule.enabled
    session.commit()
    return rule.enabled


def delete_rule(session: Session, rule_id: int) -> bool:
    rule = session.get(AutomationRule, rule_id)
    if rule is None:
        return False
    # Never delete user rules silently — callers should confirm first.
    session.delete(rule)
    session.commit()
    return True


def rule_action_to_decision(rule_action: str) -> tuple[str, str | None]:
    """
    Parse rule action string into (action_type, label_name).
    Examples:
      "archive"         → ("archive", None)
      "label:newsletter"→ ("label", "newsletter")
      "skip"            → ("skip", None)
      "never_automate"  → ("never_automate", None)
      "unsubscribe"     → ("unsubscribe", None)
    """
    if rule_action.startswith("label:"):
        return "label", rule_action[6:].strip()
    return rule_action, None
