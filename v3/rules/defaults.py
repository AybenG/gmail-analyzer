"""
Default system rules installed on first V3 run.

These are conservative, low-risk rules the system ships with.
Users can disable, delete, or override them with higher-priority rules.
System rules use priority >= 500 so user rules (priority < 500) always win.
"""
from sqlalchemy.orm import Session
from v3.rules.engine import add_rule
from storage.models import AutomationRule

_DEFAULT_RULES = [
    # Safety: always skip known important domains
    {
        "name": "skip_banking_domains",
        "description": "Never act on emails from banking/payment domains",
        "condition_field": "sender_domain",
        "condition_op": "in",
        "condition_value": "chase.com,wellsfargo.com,citi.com,barclays.co.uk,hsbc.com,amex.com,paypal.com,stripe.com,revolut.com,monzo.com",
        "action": "skip",
        "priority": 500,
        "created_by": "system",
    },
    {
        "name": "skip_edu_domains",
        "description": "Never act on emails from academic institutions",
        "condition_field": "sender_domain",
        "condition_op": "endswith",
        "condition_value": ".edu",
        "action": "skip",
        "priority": 501,
        "created_by": "system",
    },
    {
        "name": "skip_gov_domains",
        "description": "Never act on emails from government domains",
        "condition_field": "sender_domain",
        "condition_op": "endswith",
        "condition_value": ".gov",
        "action": "skip",
        "priority": 502,
        "created_by": "system",
    },
    # Auto-label for high-confidence bulk categories
    {
        "name": "auto_label_newsletter",
        "description": "Apply 'newsletter' label to confirmed newsletters (category match)",
        "condition_field": "category",
        "condition_op": "eq",
        "condition_value": "newsletter",
        "action": "label:newsletter",
        "priority": 600,
        "created_by": "system",
    },
    {
        "name": "auto_label_promotion",
        "description": "Apply 'low-priority' label to confirmed promotional emails",
        "condition_field": "category",
        "condition_op": "eq",
        "condition_value": "promotion_marketing",
        "action": "label:low-priority",
        "priority": 601,
        "created_by": "system",
    },
    {
        "name": "auto_label_automated",
        "description": "Apply 'automated' label to system/automated emails",
        "condition_field": "category",
        "condition_op": "eq",
        "condition_value": "system_automated",
        "action": "label:automated",
        "priority": 602,
        "created_by": "system",
    },
]


def install_defaults(session: Session) -> int:
    """
    Install default system rules if they don't already exist.
    Returns count of newly installed rules.
    """
    existing_names = {r.name for r in session.query(AutomationRule.name).all()}
    installed = 0
    for spec in _DEFAULT_RULES:
        if spec["name"] not in existing_names:
            add_rule(session, **spec)
            installed += 1
    return installed
