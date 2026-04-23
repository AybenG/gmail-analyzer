"""
Sender profile memory layer.

A SenderProfile row is created the first time a sender is processed by V3.
It accumulates classification history, action outcomes, and user feedback.
This data drives future automation decisions — no LLM call needed for
well-known senders with a clear history.

Key learning rule:
  If the user has approved this action type >= v3_min_approvals_for_auto times
  with an approval rate of 100%, auto_approve_enabled is set True and future
  same-action decisions for this sender become LOW risk automatically.
"""
from datetime import datetime
from sqlalchemy.orm import Session

from storage.models import SenderProfile
from config.settings import settings


def get_or_create(
    session: Session,
    sender_email: str,
    sender_name: str = "",
    sender_domain: str = "",
) -> SenderProfile:
    profile = session.get(SenderProfile, sender_email)
    if profile is None:
        profile = SenderProfile(
            sender_email=sender_email,
            sender_name=sender_name or "",
            sender_domain=sender_domain or "",
            first_seen=datetime.utcnow(),
            last_seen=datetime.utcnow(),
            classification_count=0,
            total_actions=0,
            auto_actions=0,
            user_approved_count=0,
            user_rejected_count=0,
            auto_approve_enabled=False,
            never_automate=False,
            consistent_category=False,
        )
        session.add(profile)
        session.commit()
    return profile


def update_after_classification(
    session: Session,
    sender_email: str,
    category: str,
    confidence: float,
    emails_30d: int = 0,
    emails_90d: int = 0,
) -> None:
    profile = session.get(SenderProfile, sender_email)
    if profile is None:
        return
    if profile.latest_category and profile.latest_category != category:
        profile.consistent_category = False
    elif profile.latest_category == category:
        profile.consistent_category = True
    profile.latest_category = category
    profile.latest_confidence = confidence
    profile.classification_count = (profile.classification_count or 0) + 1
    profile.emails_30d = emails_30d
    profile.emails_90d = emails_90d
    profile.last_seen = datetime.utcnow()
    profile.updated_at = datetime.utcnow()
    session.commit()


def record_action(
    session: Session,
    sender_email: str,
    action_type: str,
    status: str,
    was_auto: bool = False,
) -> None:
    profile = session.get(SenderProfile, sender_email)
    if profile is None:
        return
    profile.total_actions = (profile.total_actions or 0) + 1
    if was_auto:
        profile.auto_actions = (profile.auto_actions or 0) + 1
    profile.last_action_type = action_type
    profile.last_action_at = datetime.utcnow()
    profile.last_action_status = status
    profile.updated_at = datetime.utcnow()
    session.commit()


def record_user_feedback(
    session: Session,
    sender_email: str,
    approved: bool,
    action_type: str = "",
) -> None:
    """
    Record whether the user approved or rejected a proposed action.
    Automatically enables auto_approve if the approval threshold is met.
    """
    profile = session.get(SenderProfile, sender_email)
    if profile is None:
        return

    if approved:
        profile.user_approved_count = (profile.user_approved_count or 0) + 1
    else:
        profile.user_rejected_count = (profile.user_rejected_count or 0) + 1
        # Explicit rejection resets auto-approve
        profile.auto_approve_enabled = False

    total = (profile.user_approved_count or 0) + (profile.user_rejected_count or 0)
    profile.approval_rate = profile.user_approved_count / total if total > 0 else None

    # Learning threshold: N approvals + 100% approval rate → auto-approve
    if (
        (profile.user_approved_count or 0) >= settings.v3_min_approvals_for_auto
        and profile.approval_rate == 1.0
        and not profile.never_automate
    ):
        profile.auto_approve_enabled = True

    profile.updated_at = datetime.utcnow()
    session.commit()


def set_never_automate(session: Session, sender_email: str, value: bool = True) -> None:
    profile = session.get(SenderProfile, sender_email)
    if profile:
        profile.never_automate = value
        profile.auto_approve_enabled = False if value else profile.auto_approve_enabled
        profile.updated_at = datetime.utcnow()
        session.commit()


def set_auto_approve(session: Session, sender_email: str, value: bool = True) -> None:
    profile = session.get(SenderProfile, sender_email)
    if profile:
        profile.auto_approve_enabled = value
        profile.updated_at = datetime.utcnow()
        session.commit()


def add_note(session: Session, sender_email: str, note: str) -> None:
    profile = session.get(SenderProfile, sender_email)
    if profile:
        profile.user_note = note[:500]
        profile.updated_at = datetime.utcnow()
        session.commit()
