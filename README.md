# Gmail Automation Manager — 0-Budget, Real Working Prototype

**What this is:** a full-stack Gmail automation system — dark SaaS dashboard,
FastAPI backend, SQLite database, and a **server-side 24/7 background worker**
that keeps running when you are offline, your mobile is off, your PC is off,
and the browser is closed. Gmail access is via **Google OAuth 2.0 only**.
No plaintext passwords, no automated login, no CAPTCHA/OTP/2FA bypass — ever.

**What it is NOT (honest):** not production-ready for 100–500 accounts, not
load-tested at that scale, and not a guarantee of 24/7 on free hosting
(see [Deployment](docs/DEPLOYMENT.md) caveats). Demo data is labelled DEMO.

## Stack — why these choices (all free)
| Layer | Choice | Why |
|---|---|---|
| Backend | Python 3 + FastAPI | Free, fast, built-in docs at `/docs`, easy to hire for |
| DB | SQLite (local) | Zero cost, zero setup, queue survives restarts; schema is PostgreSQL-compatible for migration (see `db/schema.sql`) |
| Queue | SQLite-backed job table | No Redis server to pay for; interface is Redis/BullMQ-shaped so the swap is a backend change, not a rewrite |
| Scheduler | APScheduler + DB schedules | Schedules live in the DB, not in memory |
| Frontend | Vanilla HTML/CSS/JS | No build step, no bundler, works from any static host |
| Gmail | Google OAuth 2.0 + Gmail API | The only legitimate way; least-privilege scopes |
| Tokens | Fernet (AES+HMAC) | Key from env only, never in code/logs |

## Quick start (local)
```bash
cd gmail-automation-manager
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env
# 1) Generate a key and put it in .env:
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"  # -> ENCRYPTION_KEY=
# 2) Fill GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET in .env (see docs/GOOGLE_OAUTH_SETUP.md)
.venv/bin/python scripts/init_db.py --demo   # creates data/gmail_manager.db + 5 DEMO accounts
.venv/bin/uvicorn backend.app:app --host 127.0.0.1 --port 8000 --reload
# in a second terminal (the 24/7 worker — same DB, separate process):
.venv/bin/python -m worker.worker
# Dashboard: http://localhost:8000  ·  API docs: http://localhost:8000/docs
```
Or with Docker: `docker compose up -d --build` (starts api + worker together).

## What YOU must provide yourself
1. **A Google Cloud project** + OAuth client ID/secret + consent screen
   (exact steps: [docs/GOOGLE_OAUTH_SETUP.md](docs/GOOGLE_OAUTH_SETUP.md)).
   Testing-mode tokens expire after 7 days; production use needs Google verification.
2. **Each Gmail owner's individual consent** on Google's consent screen.
   There is no way to connect someone else's Gmail without them consenting.
3. **An `ENCRYPTION_KEY`** (Fernet, generated as above). Losing it means stored
   refresh tokens cannot be decrypted — accounts must re-authorize.
4. **A host for 24/7** if you want it always on (see [Deployment](docs/DEPLOYMENT.md)).
   Local runs stop when your PC sleeps. Free tiers are not guaranteed 24/7.

## Features (Phase 1 + 2 + 24/7 + Send)
- **Accounts:** CSV import (email/label/auth_status/notes; password columns rejected,
  duplicates + invalid emails reported), CRUD, status enum
  (`connected`, `authorization_required`, `access_revoked`, `invalid_config`,
  `temporarily_unavailable`, `permission_denied`, `api_error`, `completed`, `failed`).
- **Sequential queue:** one account at a time; auth failures skip to the next
  account (no infinite retry; transient failures retry max 2× with backoff);
  Start/Pause/Resume/Stop/Retry/Skip; summary report per run.
- **24/7 worker:** persistent DB-backed jobs, dedup by job key, startup recovery
  of stuck jobs, graceful shutdown, heartbeat at `/api/health/worker`,
  APScheduler + DB-persisted schedules (new-mail every 10 min, inbox every
  30 min, security checklist daily 09:00, daily report daily 22:00 — all editable).
- **Gmail features:** inbox list/search, new-mail monitoring, labels
  create/apply/remove, archive (preview-first), automation rules
  (sender→label, subject filter, newsletter archive — **never auto-deletes
  important mail**, new rules run in Test Mode first, exclusion list).
  Without a token every one of these returns `authorization_required`, never fake success.
- **Send module (B):** compose from any authorized account, To/CC/BCC, attachments
  (PDF/TXT/DOC/DOCX/XLS/XLSX/CSV/PPT/PPTX/JPG/PNG/ZIP, 25 MB total), Send Now,
  Schedule Send, Save Draft, Preview, Test Email, Cancel. Real Gmail API send
  (`users.messages.send`, MIME + base64url).
- **Bulk send (100–200/campaign):** CSV recipient import, duplicate detection,
  per-recipient status, throttled (≤10/min, ≤200/day per sender by default;
  Gmail personal ~500/day, Workspace ~2,000/day — enforced, never bypassed),
  owner approval required, **consent confirmation required**, campaign auto-pauses
  on bounces. ⚠️ Sending to people who did not opt in risks spam flags and
  account suspension — see "Bulk sending & consent" below.
- **Security:** Fernet-encrypted refresh tokens, security checklist per account
  (unverifiable items are `manual_review`, never `verified`), owner-action
  password-change flow via Google's official security page, activity/audit logs,
  role stubs (owner/admin/operator/viewer), disconnect + token revocation,
  data export + full account removal, maintenance-mode toggle, DB backup script.
- **Reports & health:** daily report (CSV export, incl. sent-email count),
  per-account health page, costs/quota page, worker health, resource monitoring.

## Bulk sending & consent — read before you send
- Only send to people who **opted in** (they asked to hear from you, or you have
  an existing relationship and a clear unsubscribe path).
- The app requires `consent_confirmed=true` and owner approval before any bulk
  campaign queues. It does not verify consent itself — that is your responsibility.
- Unsolicited bulk mail gets flagged as spam, can get the sender account
  suspended, and can get the domain blacklisted. The app pauses a campaign
  automatically when bounces/spam signals appear — do not work around that.
- Keep campaigns small and targeted (≤200/campaign), use a real sender identity,
  include an unsubscribe option in the body, and stop immediately if people complain.

## Project structure
```
backend/         FastAPI app, models, routes, services (gmail, queue, scheduler, send, bulk)
worker/          24/7 autonomous worker (persistent jobs, scheduler, graceful shutdown)
frontend/        Dark SaaS dashboard (vanilla HTML/CSS/JS, no build step)
db/              schema.sql (SQLite + PostgreSQL notes), seed_demo.csv (DEMO only)
docs/            API.md, GOOGLE_OAUTH_SETUP.md, DEPLOYMENT.md, TESTING.md
scripts/         init_db.py, backup_db.py, gmail-manager.service (systemd example)
tests/           pytest suite (15 tests)
Dockerfile, docker-compose.yml, .env.example, requirements.txt
```

## Docs
- [API reference](docs/API.md) · [Google OAuth setup](docs/GOOGLE_OAUTH_SETUP.md)
- [Deployment & free-cloud caveats](docs/DEPLOYMENT.md) · [Testing report](docs/TESTING.md)

## Known limitations (honest)
- No real auth yet (role header stub) — do not expose to the open internet; Phase 6.
- Sequential, single worker, SQLite — fine for 5–10 accounts; **not** load-tested
  for 100–500 (needs PostgreSQL + Redis/BullMQ + multi-worker; migration path in DEPLOYMENT.md).
- Gmail work without OAuth tokens returns `authorization_required` by design —
  real inbox/label/send features need real Google credentials + owner consent.
- Free hosting tiers sleep / have limits — 24/7 is deployment-dependent (TESTING.md A–C).
- `datetime.utcnow()` deprecation warnings in logs (cosmetic, Python 3.12).
