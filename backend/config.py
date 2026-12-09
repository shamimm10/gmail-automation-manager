"""Configuration — env only, no secrets in code."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{DATA_DIR}/gmail_manager.db")
ENCRYPTION_KEY = os.getenv("ENCRYPTION_KEY", "")
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "")
GOOGLE_REDIRECT_URI = os.getenv(
    "GOOGLE_REDIRECT_URI", "http://localhost:8000/api/oauth/callback"
)
GOOGLE_OAUTH_SCOPES = [
    s.strip()
    for s in os.getenv(
        "GOOGLE_OAUTH_SCOPES",
        "https://www.googleapis.com/auth/gmail.readonly,https://www.googleapis.com/auth/gmail.modify,https://www.googleapis.com/auth/gmail.send",
    ).split(",")
    if s.strip()
]
# Worker / sending limits (A: cost & quota control)
WORKER_CONCURRENCY = int(os.getenv("WORKER_CONCURRENCY", "1"))  # 1 = sequential. Raise only with Redis + PostgreSQL.
SEND_DAILY_LIMIT = int(os.getenv("SEND_DAILY_LIMIT", "200"))  # per-sender soft cap/day, well under Gmail's ~500/day (personal Gmail).
# Gmail limits (documented, not bypassed — see docs/API.md § sending):
#   personal Gmail: ~500 messages/day, Workspace: ~2,000/day (varies by plan).
#   A bulk campaign is capped at 200 recipients; the worker throttles to
#   SEND_PER_MINUTE and stops at the daily cap, resuming the next day.
SEND_PER_MINUTE = int(os.getenv("SEND_PER_MINUTE", "10"))
BULK_CAMPAIGN_MAX_RECIPIENTS = 200
SEND_MAX_ATTACHMENT_MB = 25  # Gmail hard limit
ALLOWED_ATTACHMENT_EXTS = {".pdf", ".txt", ".doc", ".docx", ".xls", ".xlsx", ".csv", ".ppt", ".pptx", ".jpg", ".jpeg", ".png", ".zip"}
DEMO_MODE = os.getenv("DEMO_MODE", "0") == "1"
APP_HOST = os.getenv("APP_HOST", "127.0.0.1")
APP_PORT = int(os.getenv("APP_PORT", "8000"))

# Least-privilege scopes — see docs/GOOGLE_OAUTH_SETUP.md
# gmail.readonly: list/search/read. gmail.modify: labels + archive (no delete, no send).
# Do NOT add gmail.send / full gmail access unless a named feature requires it.

ACCOUNT_STATUSES = [
    "connected", "authorization_required", "access_revoked", "invalid_config",
    "temporarily_unavailable", "permission_denied", "api_error", "completed", "failed",
]
