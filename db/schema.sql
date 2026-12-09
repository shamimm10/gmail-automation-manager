-- Gmail Automation Manager — schema
-- SQLite for local / 0-budget prototype. PostgreSQL-compatible notes inline.
-- PostgreSQL migration: change INTEGER PRIMARY KEY AUTOINCREMENT -> SERIAL/BIGSERIAL,
-- TEXT stays TEXT, DATETIME -> TIMESTAMPTZ, BOOLEAN stays BOOLEAN.
-- Indexes below are valid in both engines.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    label TEXT,
    auth_status TEXT NOT NULL DEFAULT 'authorization_required'
        CHECK (auth_status IN (
            'connected','authorization_required','access_revoked','invalid_config',
            'temporarily_unavailable','permission_denied','api_error','completed','failed'
        )),
    notes TEXT,
    encrypted_refresh_token TEXT,
    token_expiry DATETIME,
    is_demo INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_accounts_email ON accounts(email);
CREATE INDEX IF NOT EXISTS idx_accounts_status ON accounts(auth_status);

CREATE TABLE IF NOT EXISTS queue_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    status TEXT NOT NULL DEFAULT 'idle'
        CHECK (status IN ('idle','running','paused','stopped','completed')),
    total_accounts INTEGER NOT NULL DEFAULT 0,
    connected_count INTEGER NOT NULL DEFAULT 0,
    failed_count INTEGER NOT NULL DEFAULT 0,
    auth_required_count INTEGER NOT NULL DEFAULT 0,
    completed_count INTEGER NOT NULL DEFAULT 0,
    started_at DATETIME,
    finished_at DATETIME,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS queue_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES queue_runs(id) ON DELETE CASCADE,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','running','completed','failed','skipped','authorization_required')),
    attempts INTEGER NOT NULL DEFAULT 0,
    error_detail TEXT,
    started_at DATETIME,
    finished_at DATETIME
);
CREATE INDEX IF NOT EXISTS idx_queue_items_run ON queue_items(run_id);

CREATE TABLE IF NOT EXISTS automation_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    rule_type TEXT NOT NULL CHECK (rule_type IN ('sender_to_label','subject_filter','newsletter_archive')),
    sender TEXT,
    subject_contains TEXT,
    target_label TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    never_delete_important INTEGER NOT NULL DEFAULT 1,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS security_checklist (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    item TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'manual_review'
        CHECK (status IN ('manual_review','owner_confirmed','pending','attention')),
    -- NOTE: 'verified' is deliberately NOT a permitted value here.
    -- The Gmail API cannot verify password / 2FA / recovery settings,
    -- so those items must never be shown as verified.
    notes TEXT,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(account_id, item)
);

CREATE TABLE IF NOT EXISTS activity_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_role TEXT NOT NULL DEFAULT 'owner',
    actor TEXT NOT NULL DEFAULT 'owner',
    action TEXT NOT NULL,
    account_email TEXT,
    detail TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_activity_created ON activity_logs(created_at);

CREATE TABLE IF NOT EXISTS daily_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_date TEXT NOT NULL UNIQUE,
    total_accounts INTEGER NOT NULL DEFAULT 0,
    connected_count INTEGER NOT NULL DEFAULT 0,
    failed_count INTEGER NOT NULL DEFAULT 0,
    auth_required_count INTEGER NOT NULL DEFAULT 0,
    completed_tasks INTEGER NOT NULL DEFAULT 0,
    new_emails_detected INTEGER NOT NULL DEFAULT 0,
    emails_archived INTEGER NOT NULL DEFAULT 0,
    labels_applied INTEGER NOT NULL DEFAULT 0,
    queue_completion_rate REAL NOT NULL DEFAULT 0,
    payload_json TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS team_members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    role TEXT NOT NULL DEFAULT 'viewer'
        CHECK (role IN ('owner','admin','operator','viewer')),
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- 24/7 cloud automation additions (Phase 1 addendum)
CREATE TABLE IF NOT EXISTS scheduled_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    task TEXT NOT NULL,
    interval_minutes INTEGER,
    time_of_day TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    last_run_at DATETIME,
    next_run_at DATETIME,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS job_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_key TEXT NOT NULL UNIQUE,
    task TEXT NOT NULL,
    account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    next_retry_at DATETIME,
    error_detail TEXT,
    payload_json TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON job_records(status);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL DEFAULT 'dashboard',
    title TEXT NOT NULL,
    detail TEXT,
    account_email TEXT,
    is_read INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
-- Default schedules (editable from dashboard / API)
INSERT OR IGNORE INTO scheduled_jobs (id, name, task, interval_minutes, time_of_day, enabled, created_at) VALUES
 (1, 'New-email monitoring', 'new_email_monitor', 10, NULL, 1, CURRENT_TIMESTAMP),
 (2, 'Inbox organization', 'inbox_organize', 30, NULL, 1, CURRENT_TIMESTAMP),
 (3, 'Security checklist', 'security_checklist', NULL, '09:00', 1, CURRENT_TIMESTAMP),
 (4, 'Daily report', 'daily_report', NULL, '22:00', 1, CURRENT_TIMESTAMP);

-- A/B additions: duplicate prevention, exclusions, sent mail, API usage, settings
ALTER TABLE accounts ADD COLUMN last_sync_at DATETIME;
ALTER TABLE accounts ADD COLUMN last_activity_at DATETIME;
ALTER TABLE accounts ADD COLUMN last_error TEXT;
ALTER TABLE accounts ADD COLUMN pending_tasks INTEGER NOT NULL DEFAULT 0;
ALTER TABLE accounts ADD COLUMN completed_tasks INTEGER NOT NULL DEFAULT 0;
CREATE TABLE IF NOT EXISTS processed_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    gmail_message_id TEXT NOT NULL,
    rule_id INTEGER REFERENCES automation_rules(id) ON DELETE CASCADE,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    action TEXT NOT NULL,
    processed_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(gmail_message_id, rule_id)
);
CREATE TABLE IF NOT EXISTS exclusions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pattern TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL DEFAULT 'sender',
    reason TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS sent_emails (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    idempotency_key TEXT NOT NULL UNIQUE,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    recipients_to TEXT NOT NULL,
    recipients_cc TEXT,
    recipients_bcc TEXT,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    attachments_json TEXT,
    status TEXT NOT NULL DEFAULT 'draft',
    scheduled_for DATETIME,
    sent_at DATETIME,
    gmail_message_id TEXT,
    error_detail TEXT,
    is_test INTEGER NOT NULL DEFAULT 0,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_sent_status ON sent_emails(status);
CREATE TABLE IF NOT EXISTS api_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day TEXT NOT NULL,
    operation TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 0,
    UNIQUE(day, operation)
);
CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT '',
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
INSERT OR IGNORE INTO app_settings (key, value, updated_at) VALUES ('maintenance_mode', 'off', CURRENT_TIMESTAMP);

-- Bulk campaigns (100-200 recipients, throttled)
CREATE TABLE IF NOT EXISTS bulk_campaigns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    attachments_json TEXT,
    status TEXT NOT NULL DEFAULT 'draft',
    consent_confirmed INTEGER NOT NULL DEFAULT 0,
    daily_cap INTEGER NOT NULL DEFAULT 200,
    per_minute_rate INTEGER NOT NULL DEFAULT 10,
    total_recipients INTEGER NOT NULL DEFAULT 0,
    sent_count INTEGER NOT NULL DEFAULT 0,
    failed_count INTEGER NOT NULL DEFAULT 0,
    duplicate_count INTEGER NOT NULL DEFAULT 0,
    pause_reason TEXT,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS campaign_recipients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    campaign_id INTEGER NOT NULL REFERENCES bulk_campaigns(id) ON DELETE CASCADE,
    email TEXT NOT NULL,
    name TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    idempotency_key TEXT NOT NULL UNIQUE,
    gmail_message_id TEXT,
    error_detail TEXT,
    sent_at DATETIME,
    UNIQUE(campaign_id, email)
);
CREATE INDEX IF NOT EXISTS idx_campaign_recipients_campaign ON campaign_recipients(campaign_id);
