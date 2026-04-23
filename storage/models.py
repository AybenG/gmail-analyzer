from datetime import datetime
from sqlalchemy import Boolean, Column, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import declarative_base

Base = declarative_base()


# ── V1 / V2 models ────────────────────────────────────────────────────────────

class Email(Base):
    __tablename__ = "emails"

    id = Column(String, primary_key=True)
    thread_id = Column(String)
    sender_name = Column(String)
    sender_email = Column(String, nullable=False, index=True)
    sender_domain = Column(String)
    subject = Column(Text)
    date = Column(DateTime)
    snippet = Column(Text)
    has_unsubscribe = Column(Boolean, default=False)
    list_unsubscribe = Column(Text)
    list_unsubscribe_post = Column(Text)
    list_id = Column(String)
    is_bulk = Column(Boolean, default=False)
    fetched_at = Column(DateTime, default=datetime.utcnow)


class Sender(Base):
    __tablename__ = "senders"

    sender_email = Column(String, primary_key=True)
    sender_name = Column(String)
    sender_domain = Column(String)
    email_count = Column(Integer, default=0)
    first_seen = Column(DateTime)
    last_seen = Column(DateTime)
    has_unsubscribe = Column(Boolean, default=False)
    list_id = Column(String)
    category = Column(String)
    confidence = Column(Float)
    is_low_value = Column(Boolean)
    classification_source = Column(String)
    explanation = Column(Text)
    classified_at = Column(DateTime)


class ActionRecommendation(Base):
    """V2: Per-sender action recommendation generated each run."""
    __tablename__ = "action_recommendations"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(String, nullable=False, index=True)
    sender_email = Column(String, nullable=False, index=True)
    category = Column(String)
    recommended_action = Column(String)
    action_confidence = Column(Float)
    risk_level = Column(String)
    reason = Column(Text)
    requires_confirmation = Column(Boolean, default=True)
    unsubscribe_url = Column(Text)
    unsubscribe_mailto = Column(Text)
    unsubscribe_method = Column(String)
    label_name = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)


class ActionLog(Base):
    """V2/V3: Immutable audit trail of every executed action."""
    __tablename__ = "action_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(String, nullable=False, index=True)
    sender_email = Column(String, nullable=False, index=True)
    action_type = Column(String)      # unsubscribe / archive / label / skipped
    status = Column(String)           # success / failed / skipped / pending / dry_run
    detail = Column(Text)
    error_message = Column(Text)
    messages_affected = Column(Integer, default=0)
    executed_at = Column(DateTime, default=datetime.utcnow)
    approved_by = Column(String, default="user_cli")  # user_cli / auto_rule / auto_learned
    # V3 rollback support
    is_rolled_back = Column(Boolean, default=False)
    rolled_back_at = Column(DateTime)
    # V3 explainability
    rule_matched = Column(String)     # rule name that triggered this, if any
    risk_explanation = Column(Text)   # why this risk level was assigned


# ── V3 models ─────────────────────────────────────────────────────────────────

class SenderProfile(Base):
    """V3: Persistent memory of each sender — learned over time."""
    __tablename__ = "sender_profiles"

    sender_email = Column(String, primary_key=True)
    sender_name = Column(String)
    sender_domain = Column(String)

    # Classification memory
    latest_category = Column(String)
    latest_confidence = Column(Float)
    classification_count = Column(Integer, default=0)
    consistent_category = Column(Boolean, default=False)  # all classifications match

    # Email frequency
    emails_30d = Column(Integer, default=0)
    emails_90d = Column(Integer, default=0)

    # Action history
    total_actions = Column(Integer, default=0)
    auto_actions = Column(Integer, default=0)    # actions taken automatically (no user prompt)
    last_action_type = Column(String)
    last_action_at = Column(DateTime)
    last_action_status = Column(String)

    # User feedback — drives future automation decisions
    user_approved_count = Column(Integer, default=0)
    user_rejected_count = Column(Integer, default=0)
    approval_rate = Column(Float)                # approved / (approved + rejected)
    auto_approve_enabled = Column(Boolean, default=False)  # user explicitly allows automation
    never_automate = Column(Boolean, default=False)        # user explicitly blocks automation
    user_note = Column(Text)

    # Timestamps
    first_seen = Column(DateTime)
    last_seen = Column(DateTime)
    updated_at = Column(DateTime, default=datetime.utcnow)


class AutomationRule(Base):
    """V3: User-defined (or system) rules that override LLM decisions."""
    __tablename__ = "automation_rules"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String, nullable=False)
    description = Column(Text)

    # Condition
    condition_field = Column(String)   # sender_email | sender_domain | category | emails_30d
    condition_op = Column(String)      # eq | contains | gte | lte | in
    condition_value = Column(String)

    # Action
    # "archive" | "label:<name>" | "unsubscribe" | "skip" | "never_automate"
    action = Column(String, nullable=False)

    # Metadata
    priority = Column(Integer, default=100)   # lower number = evaluated first
    enabled = Column(Boolean, default=True)
    created_by = Column(String, default="user")   # user | system
    trigger_count = Column(Integer, default=0)
    last_triggered = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)


class PendingDecision(Base):
    """V3: MEDIUM-risk decisions queued for user review."""
    __tablename__ = "pending_decisions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(String, nullable=False, index=True)
    sender_email = Column(String, nullable=False, index=True)
    category = Column(String)
    proposed_action = Column(String)     # what V3 wants to do
    risk_level = Column(String)          # always "medium" here
    reason = Column(Text)                # decision engine reason
    risk_explanation = Column(Text)      # why it wasn't auto-executed
    rule_matched = Column(String)
    action_confidence = Column(Float)
    label_name = Column(String)
    unsubscribe_url = Column(Text)
    unsubscribe_method = Column(String)

    # Review outcome
    created_at = Column(DateTime, default=datetime.utcnow)
    reviewed_at = Column(DateTime)
    user_decision = Column(String)       # approved | rejected | snoozed | pending
    is_expired = Column(Boolean, default=False)   # auto-expire after N days


class SyncState(Base):
    """V3: Gmail incremental sync state. Single row (id=1)."""
    __tablename__ = "sync_state"

    id = Column(Integer, primary_key=True, default=1)
    history_id = Column(String)
    last_sync_at = Column(DateTime)
    total_emails_processed = Column(Integer, default=0)
    last_error = Column(Text)
    last_error_at = Column(DateTime)


class WeeklyMetrics(Base):
    """V3: Aggregated stats per week for the dashboard."""
    __tablename__ = "weekly_metrics"

    id = Column(Integer, primary_key=True, autoincrement=True)
    week_start = Column(DateTime, nullable=False, index=True)
    week_end = Column(DateTime)
    emails_processed = Column(Integer, default=0)
    senders_classified = Column(Integer, default=0)
    actions_auto = Column(Integer, default=0)
    actions_user_approved = Column(Integer, default=0)
    actions_user_rejected = Column(Integer, default=0)
    actions_failed = Column(Integer, default=0)
    unsubscribes_sent = Column(Integer, default=0)
    archives_done = Column(Integer, default=0)
    labels_applied = Column(Integer, default=0)
    messages_affected = Column(Integer, default=0)
    protected_skips = Column(Integer, default=0)   # high-risk, never acted on
