"""
V3 Risk Classifier.

Decides whether an action can be:
  LOW    → auto-execute immediately (no user prompt)
  MEDIUM → queue for user review
  HIGH   → never act, log only

The classifier is purely deterministic — no LLM. All thresholds are in settings.
The LLM classifies *what* the sender is; this module classifies *how safe* it is
to act on that classification automatically.

Trust hierarchy (highest → lowest):
  1. user never_automate flag → always HIGH
  2. protected category → always HIGH
  3. explicit user-created rule → always LOW
  4. user learned preference (auto_approve_enabled) → LOW for same action type
  5. high-confidence classification + safe action → LOW
  6. everything else → MEDIUM or HIGH based on thresholds
"""
from storage.models import SenderProfile, AutomationRule
from classifier.categories import Category
from config.settings import settings

PROTECTED = {
    Category.TRANSACTIONAL_IMPORTANT.value,
    Category.WORK_SCHOOL_IMPORTANT.value,
    Category.PERSONAL_HUMAN.value,
}

SAFE_CATEGORIES = {
    Category.NEWSLETTER.value,
    Category.PROMOTION_MARKETING.value,
}

# Actions that can never be automatically executed regardless of confidence
NEVER_AUTO_ACTIONS = {"unsubscribe"}


def classify_risk(
    category: str,
    confidence: float,
    action: str,
    profile: SenderProfile | None,
    rule: AutomationRule | None,
) -> tuple[str, str]:
    """
    Returns (risk_level, explanation).
    risk_level: "low" | "medium" | "high"
    explanation: human-readable reason for the assigned level
    """

    # ── Absolute HIGH — no exceptions ────────────────────────────────────────

    if profile and profile.never_automate:
        return "high", "User has set 'never automate' for this sender"

    if category in PROTECTED:
        return "high", f"Category '{category}' is protected — automation permanently disabled"

    if category == Category.UNKNOWN.value:
        return "high", "Category is unknown — cannot safely automate"

    if confidence < settings.v3_confidence_min_medium:
        return "high", f"Classification confidence {confidence:.0%} is below minimum threshold ({settings.v3_confidence_min_medium:.0%})"

    # ── Unsubscribe: always MEDIUM at best ────────────────────────────────────
    # Unsubscribes are irreversible side-effects outside Gmail. Always confirm.

    if action == "unsubscribe":
        if rule and rule.created_by == "user":
            return "medium", f"User rule '{rule.name}' recommends unsubscribe — still requires confirmation (irreversible)"
        return "medium", "Unsubscribe is an external irreversible action — always requires user confirmation"

    # ── Absolute LOW — highest trust ─────────────────────────────────────────

    # Explicit user-created rule — the user defined exactly what to do
    if rule and rule.created_by == "user" and rule.action not in ("skip", "never_automate"):
        return "low", f"User rule '{rule.name}' matched — executing per explicit user preference"

    # User has approved this same action for this sender enough times
    if (
        profile
        and profile.auto_approve_enabled
        and profile.last_action_type == action
        and (profile.user_approved_count or 0) >= settings.v3_min_approvals_for_auto
        and (profile.approval_rate or 0) >= 1.0
    ):
        return (
            "low",
            f"User approved '{action}' for this sender {profile.user_approved_count}x "
            f"with {profile.approval_rate:.0%} approval rate — auto-approved by learned preference",
        )

    # High-confidence label on a safe category — safest possible action
    if (
        action == "label"
        and category in SAFE_CATEGORIES
        and confidence >= settings.v3_confidence_min_low
    ):
        return "low", f"High-confidence {category} ({confidence:.0%}) with label action — low risk, safe to auto-apply"

    # High-confidence archive on a well-established safe sender
    if (
        action == "archive"
        and category in SAFE_CATEGORIES
        and confidence >= settings.v3_confidence_min_low
        and profile is not None
        and (profile.classification_count or 0) >= settings.v3_min_classifications_for_auto
        and profile.consistent_category
    ):
        return (
            "low",
            f"Consistently classified {category} sender ({profile.classification_count}x), "
            f"high confidence ({confidence:.0%}) — safe to archive automatically",
        )

    # ── Confidence gate for MEDIUM ────────────────────────────────────────────

    if confidence < settings.v3_confidence_min_low:
        return (
            "medium",
            f"Confidence {confidence:.0%} below LOW threshold ({settings.v3_confidence_min_low:.0%}) — queuing for review",
        )

    # ── Default: MEDIUM ───────────────────────────────────────────────────────

    reason_parts = []
    if profile is None or (profile.classification_count or 0) < settings.v3_min_classifications_for_auto:
        reason_parts.append("insufficient classification history for this sender")
    if not (profile and profile.consistent_category):
        reason_parts.append("inconsistent past classifications")
    if not reason_parts:
        reason_parts.append("conservative default for first-time action")

    return "medium", f"Queued for user review: {'; '.join(reason_parts)}"
