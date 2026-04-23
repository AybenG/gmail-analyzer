"""
Action decision engine.
Converts a classified sender dict into a structured action recommendation.
The LLM classifies — this module decides what to DO about it.
It never executes anything; that is the executor's job.
"""
from classifier.categories import Category
from config.settings import settings

# These categories must never be acted upon automatically.
PROTECTED_CATEGORIES = {
    Category.TRANSACTIONAL_IMPORTANT.value,
    Category.WORK_SCHOOL_IMPORTANT.value,
    Category.PERSONAL_HUMAN.value,
}

UNSUBSCRIBE_ELIGIBLE = {
    Category.NEWSLETTER.value,
    Category.PROMOTION_MARKETING.value,
}

LABEL_MAP = {
    Category.NEWSLETTER.value: "newsletter",
    Category.PROMOTION_MARKETING.value: "low-priority",
    Category.SPAM_SUSPICIOUS.value: "review-spam",
    Category.SYSTEM_AUTOMATED.value: "automated",
}


def decide_action(sender: dict) -> dict:
    """
    Returns a recommendation dict for a single sender.
    Always sets requires_confirmation=True — V2 never auto-executes.
    """
    category = sender.get("category", "unknown")
    confidence = float(sender.get("confidence") or 0.0)
    has_unsub = sender.get("has_unsubscribe", False)
    unsub_method = sender.get("unsubscribe_method", "none")

    # Rule 1: Protected categories — hard stop.
    if category in PROTECTED_CATEGORIES:
        return _no_action(sender, "Protected category — actions permanently disabled for safety")

    # Rule 2: Unknown category — don't guess.
    if category == Category.UNKNOWN.value:
        return _ignore(sender, "Category unknown — mark for manual review")

    # Rule 3: Low classification confidence — don't act.
    if confidence < settings.v2_action_confidence_min:
        return _no_action(sender, f"Classification confidence {confidence:.0%} is below the {settings.v2_action_confidence_min:.0%} threshold")

    # Rule 4: Suspected spam — archive only. Never unsubscribe from spam;
    # real spammers use unsubscribe links to confirm active addresses.
    if category == Category.SPAM_SUSPICIOUS.value:
        return _recommend(
            sender,
            action="archive",
            confidence=round(confidence * 0.80, 2),
            risk="high",
            reason="Suspected spam. Archive recommended. Do NOT unsubscribe — unsubscribe links from spam confirm your address to spammers.",
        )

    # Rule 5: Newsletter/promo + one-click unsubscribe (RFC 8058 POST) — safest path.
    if category in UNSUBSCRIBE_ELIGIBLE and unsub_method == "one_click":
        return _recommend(
            sender,
            action="unsubscribe",
            confidence=min(confidence, 0.95),
            risk="low",
            reason=f"{category.replace('_', ' ').title()}: one-click POST unsubscribe available (RFC 8058). Safest method.",
        )

    # Rule 6: Newsletter/promo + HTTP link (requires browser, no auto-POST).
    if category in UNSUBSCRIBE_ELIGIBLE and unsub_method == "http":
        return _recommend(
            sender,
            action="unsubscribe",
            confidence=round(confidence * 0.88, 2),
            risk="medium",
            reason=f"{category.replace('_', ' ').title()}: HTTP unsubscribe link available. Will open browser — no automatic POST.",
        )

    # Rule 7: Newsletter/promo + mailto only — label instead of unsubscribe.
    if category in UNSUBSCRIBE_ELIGIBLE and has_unsub and unsub_method == "mailto":
        return _recommend(
            sender,
            action="label",
            confidence=round(confidence * 0.82, 2),
            risk="low",
            reason=f"{category.replace('_', ' ').title()}: unsubscribe is mailto-only. Applying label instead of sending email automatically.",
            label=LABEL_MAP.get(category, "low-priority"),
        )

    # Rule 8: Newsletter/promo with no unsubscribe header — label for organisation.
    if category in UNSUBSCRIBE_ELIGIBLE:
        return _recommend(
            sender,
            action="label",
            confidence=round(confidence * 0.78, 2),
            risk="low",
            reason=f"{category.replace('_', ' ').title()}: no unsubscribe header found. Applying label to organise inbox.",
            label=LABEL_MAP.get(category, "low-priority"),
        )

    # Rule 9: System/automated email — label only.
    if category == Category.SYSTEM_AUTOMATED.value:
        return _recommend(
            sender,
            action="label",
            confidence=round(confidence * 0.72, 2),
            risk="low",
            reason="System/automated email. Labelling for inbox organisation.",
            label=LABEL_MAP.get(category, "automated"),
        )

    return _no_action(sender, "No action criteria matched for this category")


# ── Internal helpers ───────────────────────────────────────────────────────────

def _base(sender: dict) -> dict:
    return {
        "sender": sender.get("sender_email"),
        "category": sender.get("category"),
        "requires_confirmation": True,
        "label_name": None,
        "unsubscribe_url": sender.get("unsubscribe_url"),
        "unsubscribe_mailto": sender.get("unsubscribe_mailto"),
        "unsubscribe_method": sender.get("unsubscribe_method", "none"),
    }


def _no_action(sender: dict, reason: str) -> dict:
    return {**_base(sender), "recommended_action": "none", "action_confidence": 0.0, "risk_level": "low", "reason": reason}


def _ignore(sender: dict, reason: str) -> dict:
    return {**_base(sender), "recommended_action": "ignore", "action_confidence": 0.0, "risk_level": "low", "reason": reason}


def _recommend(sender: dict, action: str, confidence: float, risk: str, reason: str, label: str = None) -> dict:
    return {
        **_base(sender),
        "recommended_action": action,
        "action_confidence": round(confidence, 2),
        "risk_level": risk,
        "reason": reason,
        "label_name": label,
    }
