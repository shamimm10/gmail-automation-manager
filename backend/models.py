"""SQLAlchemy models — mirrors db/schema.sql."""
from datetime import datetime
from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint

from .database import Base


class Account(Base):
    __tablename__ = "accounts"
    id = Column(Integer, primary_key=True)
    email = Column(String, unique=True, nullable=False, index=True)
    label = Column(String, nullable=True)
    auth_status = Column(String, nullable=False, default="authorization_required", index=True)
    notes = Column(Text, nullable=True)
    encrypted_refresh_token = Column(Text, nullable=True)
    token_expiry = Column(DateTime, nullable=True)
    # A3 — account health (updated by worker / queue runs)
    last_sync_at = Column(DateTime, nullable=True)
    last_activity_at = Column(DateTime, nullable=True)
    last_error = Column(Text, nullable=True)
    pending_tasks = Column(Integer, nullable=False, default=0)
    completed_tasks = Column(Integer, nullable=False, default=0)
    is_demo = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class QueueRun(Base):
    __tablename__ = "queue_runs"
    id = Column(Integer, primary_key=True)
    status = Column(String, nullable=False, default="idle")
    total_accounts = Column(Integer, nullable=False, default=0)
    connected_count = Column(Integer, nullable=False, default=0)
    failed_count = Column(Integer, nullable=False, default=0)
    auth_required_count = Column(Integer, nullable=False, default=0)
    completed_count = Column(Integer, nullable=False, default=0)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class QueueItem(Base):
    __tablename__ = "queue_items"
    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("queue_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    account_id = Column(Integer, ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False)
    position = Column(Integer, nullable=False)
    status = Column(String, nullable=False, default="pending")
    attempts = Column(Integer, nullable=False, default=0)
    error_detail = Column(Text, nullable=True)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)


class AutomationRule(Base):
    __tablename__ = "automation_rules"
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    rule_type = Column(String, nullable=False)
    sender = Column(String, nullable=True)
    subject_contains = Column(String, nullable=True)
    target_label = Column(String, nullable=True)
    enabled = Column(Boolean, nullable=False, default=True)
    never_delete_important = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class SecurityChecklist(Base):
    __tablename__ = "security_checklist"
    id = Column(Integer, primary_key=True)
    account_id = Column(Integer, ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False)
    item = Column(String, nullable=False)
    status = Column(String, nullable=False, default="manual_review")
    notes = Column(Text, nullable=True)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    __table_args__ = (UniqueConstraint("account_id", "item", name="uq_checklist_account_item"),)


class ActivityLog(Base):
    __tablename__ = "activity_logs"
    id = Column(Integer, primary_key=True)
    actor_role = Column(String, nullable=False, default="owner")
    actor = Column(String, nullable=False, default="owner")
    action = Column(String, nullable=False)
    account_email = Column(String, nullable=True)
    detail = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class DailyReport(Base):
    __tablename__ = "daily_reports"
    id = Column(Integer, primary_key=True)
    report_date = Column(String, nullable=False, unique=True)
    total_accounts = Column(Integer, nullable=False, default=0)
    connected_count = Column(Integer, nullable=False, default=0)
    failed_count = Column(Integer, nullable=False, default=0)
    auth_required_count = Column(Integer, nullable=False, default=0)
    completed_tasks = Column(Integer, nullable=False, default=0)
    new_emails_detected = Column(Integer, nullable=False, default=0)
    emails_archived = Column(Integer, nullable=False, default=0)
    labels_applied = Column(Integer, nullable=False, default=0)
    queue_completion_rate = Column(Float, nullable=False, default=0.0)
    payload_json = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class ScheduledJob(Base):
    """A recurring automation schedule, persisted in the DB (not in-memory).
    The scheduler loads these on startup, so schedules survive restarts.
    task: new_email_monitor | inbox_organize | security_checklist | daily_report"""
    __tablename__ = "scheduled_jobs"
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    task = Column(String, nullable=False)
    interval_minutes = Column(Integer, nullable=True)
    time_of_day = Column(String, nullable=True)  # "22:00" for daily tasks
    enabled = Column(Boolean, nullable=False, default=True)
    last_run_at = Column(DateTime, nullable=True)
    next_run_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class JobRecord(Base):
    """One persistent background job. The queue lives in the DB, so it
    survives server/worker restarts. job_key is unique for dedup:
    '<task>:<account_id>:<YYYY-MM-DD>' (or '<task>:all:<date>')."""
    __tablename__ = "job_records"
    id = Column(Integer, primary_key=True)
    job_key = Column(String, nullable=False, unique=True, index=True)
    task = Column(String, nullable=False)
    account_id = Column(Integer, ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    status = Column(String, nullable=False, default="pending")  # pending|running|completed|failed
    attempts = Column(Integer, nullable=False, default=0)
    max_attempts = Column(Integer, nullable=False, default=3)
    next_retry_at = Column(DateTime, nullable=True)
    error_detail = Column(Text, nullable=True)
    payload_json = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class Notification(Base):
    __tablename__ = "notifications"
    id = Column(Integer, primary_key=True)
    kind = Column(String, nullable=False, default="dashboard")  # dashboard|email
    title = Column(String, nullable=False)
    detail = Column(Text, nullable=True)
    account_email = Column(String, nullable=True)
    is_read = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class ProcessedMessage(Base):
    """A1 — duplicate prevention: a Gmail message is processed by a rule
    at most once. (gmail_message_id, rule_id) is unique; re-runs skip it
    unless the owner explicitly re-runs (which deletes this row first)."""
    __tablename__ = "processed_messages"
    id = Column(Integer, primary_key=True)
    gmail_message_id = Column(String, nullable=False)
    rule_id = Column(Integer, ForeignKey("automation_rules.id", ondelete="CASCADE"), nullable=True)
    account_id = Column(Integer, ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False)
    action = Column(String, nullable=False)
    processed_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    __table_args__ = (UniqueConstraint("gmail_message_id", "rule_id", name="uq_processed_msg_rule"),)


class Exclusion(Base):
    """A2 — exclusion list: senders/subjects never auto-archived/deleted."""
    __tablename__ = "exclusions"
    id = Column(Integer, primary_key=True)
    pattern = Column(String, nullable=False, unique=True)
    kind = Column(String, nullable=False, default="sender")  # sender|subject
    reason = Column(String, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class SentEmail(Base):
    """B — file/document sending. idempotency_key is unique: a retry with the
    same key never sends twice. Status: draft|scheduled|sent|failed|cancelled."""
    __tablename__ = "sent_emails"
    id = Column(Integer, primary_key=True)
    idempotency_key = Column(String, nullable=False, unique=True, index=True)
    account_id = Column(Integer, ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False)
    recipients_to = Column(Text, nullable=False)
    recipients_cc = Column(Text, nullable=True)
    recipients_bcc = Column(Text, nullable=True)
    subject = Column(String, nullable=False)
    body = Column(Text, nullable=False)
    attachments_json = Column(Text, nullable=True)  # [{filename, size, content_type}] — files stored under data/attachments/
    status = Column(String, nullable=False, default="draft")
    scheduled_for = Column(DateTime, nullable=True)
    sent_at = Column(DateTime, nullable=True)
    gmail_message_id = Column(String, nullable=True)
    error_detail = Column(Text, nullable=True)
    is_test = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class BulkCampaign(Base):
    """Bulk send campaign — 100-200 recipients per campaign (hard max 200).
    Throttled by the worker; never bypasses Gmail quota.
    status: draft|awaiting_approval|queued|running|paused|completed|failed
    pause_reason: e.g. 'bounce_detected', 'daily_cap_reached', 'rate_limited', 'owner_paused'.
    Consent: the owner must confirm recipients opted in (consent_confirmed).
    Sending to people who did not consent risks spam flags / suspension —
    see README § Bulk sending & consent."""
    __tablename__ = "bulk_campaigns"
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    account_id = Column(Integer, ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False)
    subject = Column(String, nullable=False)
    body = Column(Text, nullable=False)
    attachments_json = Column(Text, nullable=True)
    status = Column(String, nullable=False, default="draft")
    consent_confirmed = Column(Boolean, nullable=False, default=False)
    daily_cap = Column(Integer, nullable=False, default=200)
    per_minute_rate = Column(Integer, nullable=False, default=10)
    total_recipients = Column(Integer, nullable=False, default=0)
    sent_count = Column(Integer, nullable=False, default=0)
    failed_count = Column(Integer, nullable=False, default=0)
    duplicate_count = Column(Integer, nullable=False, default=0)
    pause_reason = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class CampaignRecipient(Base):
    """One recipient in a campaign. Per-recipient status; (campaign_id, email)
    is unique — duplicate detection at import. idempotency_key prevents
    double-sending the same recipient on retry."""
    __tablename__ = "campaign_recipients"
    id = Column(Integer, primary_key=True)
    campaign_id = Column(Integer, ForeignKey("bulk_campaigns.id", ondelete="CASCADE"), nullable=False, index=True)
    email = Column(String, nullable=False)
    name = Column(String, nullable=True)
    status = Column(String, nullable=False, default="pending")  # pending|sent|failed|duplicate|bounced
    idempotency_key = Column(String, nullable=False, unique=True, index=True)
    gmail_message_id = Column(String, nullable=True)
    error_detail = Column(Text, nullable=True)
    sent_at = Column(DateTime, nullable=True)
    __table_args__ = (UniqueConstraint("campaign_id", "email", name="uq_campaign_recipient"),)


class ApiUsage(Base):
    """A5 — Gmail API quota monitoring: one row per day per operation."""
    __tablename__ = "api_usage"
    id = Column(Integer, primary_key=True)
    day = Column(String, nullable=False)
    operation = Column(String, nullable=False)  # list|search|send|label|archive|profile
    count = Column(Integer, nullable=False, default=0)
    __table_args__ = (UniqueConstraint("day", "operation", name="uq_api_usage_day_op"),)


class AppSetting(Base):
    """A4 — maintenance mode toggle + other admin settings, persisted in DB."""
    __tablename__ = "app_settings"
    key = Column(String, primary_key=True)
    value = Column(String, nullable=False, default="")
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class TeamMember(Base):
    __tablename__ = "team_members"
    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    email = Column(String, unique=True, nullable=False)
    role = Column(String, nullable=False, default="viewer")
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
