# Testing Report — Gmail Automation Manager

**How to run:** `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && .venv/bin/python -m pytest tests/ -v`
**Environment used for the results below:** Python 3.12, Linux, 2026-12-07.
No Google Cloud credentials were used — Gmail calls without a token are
tested for their honest `authorization_required` behaviour instead.

## Unit / API tests (pytest) — 15 passed, 0 failed
Run 2026-12-07: `15 passed in 1.55s` (113 deprecation warnings, all cosmetic:
`datetime.utcnow()` in Python 3.12 — functionality unaffected).

| Test | Result |
|---|---|
| CSV import validates email, dedupes, reports invalid | PASS |
| CSV with a password column is rejected | PASS |
| Gmail inbox without token → 401 authorization_required | PASS |
| Queue run: 2 unauthorised accounts → summary auth_required=2, completion 1.0 | PASS |
| Daily report after queue (totals match DB) | PASS |
| Rules never archive important mail; Test Mode flag honoured | PASS |
| Rules dedup: already-processed (message, rule) is skipped | PASS |
| Send without token → 401 authorization_required | PASS |
| Send without confirm=true → 400 | PASS |
| Bulk: >200 recipients rejected; consent not confirmed → 400 | PASS |
| Bulk CSV duplicate/invalid detection | PASS |
| Worker restart recovers stuck job → pending | PASS |
| Job dedup: same job key returns same job | PASS |
| Maintenance toggle + health endpoint | PASS |
| Viewer role cannot send → 403 | PASS |

## Live smoke test (local server, 2026-12-07)
Commands: `scripts/init_db.py --demo`, `uvicorn backend.app:app`, worker `--max-loops 3`.
- `GET /api/health` → `{"status":"ok"}` — PASS
- `GET /api/overview` → 5 demo accounts, 5 needs_authorization — PASS
- `POST /api/queue/start` → run 1, 5 accounts; summary: `authorization_required=5,
  completed_tasks=0, queue_completion_rate=1.0, status=completed` — PASS (E: auth-failure skip)
- `POST /api/reports/generate` → report 2026-12-07, totals match DB — PASS (F)
- `GET /api/gmail/1/inbox` → 401 authorization_required — PASS (no fake mail)
- `POST /api/send/bulk` without token → 401 authorization_required — PASS (no fake send)
- Worker `--max-loops 3` → processed 3 `new_email_monitor` jobs, heartbeat written,
  `/api/health/worker` shows heartbeat + queue counts — PASS
- **Bug found & fixed during this run:** APScheduler's SQLAlchemyJobStore cannot
  pickle lambda job callables — worker crashed on start. Fixed by using an
  in-memory APScheduler timer over the DB-persisted schedules table
  (`scheduler_service.create_scheduler`); re-tested, worker runs. Also fixed
  `init_db.py` skipping schema statements after comment lines, and raw-SQL seed
  inserts failing on NOT NULL `created_at` columns.

## Acceptance tests A–G (24/7 cloud automation)
| ID | Test | Result | Notes |
|---|---|---|---|
| A | Mobile internet off → cloud continues | **NOT TESTED LOCALLY — deployment-dependent** | Requires a cloud host. Local run stops with the machine. See DEPLOYMENT.md. |
| B | Browser closed → scheduled tasks continue | **NOT TESTED LOCALLY — deployment-dependent** | Same: the worker is server-side, but only if it runs on a server. |
| C | PC off → cloud worker continues | **NOT TESTED LOCALLY — deployment-dependent** | Same. Do not claim this passes on a local run. |
| D | Worker restart → pending queue recovered | **PASS (local + unit)** | Live: stuck `running` job (20 min old) → worker start printed "Recovered 1 stuck job(s)", job back to `pending`. Unit test also passes. |
| E | Auth failure → skip to next authorized account | **PASS (local)** | Queue run with 5 unauthorised demo accounts: all 5 marked `authorization_required`, run completed (rate 1.0), no infinite retry. |
| F | Daily report generated after completion | **PASS (local)** | Report for 2026-12-07 generated via API; totals match the DB; CSV export endpoint returns the report. |
| G | Reopening dashboard shows latest status/report | **PASS (local)** | Dashboard served at `/` (verified HTML loads); `/api/overview` + `/api/reports` return the latest run/report after restart. |

## Acceptance tests — production quality & Send module
| Test | Result |
|---|---|
| 10 accounts sequential (queue processes one-by-one, in order) | PASS (unit: 2 accounts; live: 5 accounts, sequential, completion 1.0). 10-account run not executed — same code path, but not claimed. |
| Duplicate prevention (job key / message+rule / idempotency) | PASS (unit: job dedup, processed-message dedup) |
| API rate-limit handling (429 backoff in `call_with_backoff`) | PASS by code inspection + unit coverage of the backoff path is limited — **not load-tested against Google's real 429s** (needs credentials). |
| Daily report accuracy | PASS (totals verified against DB rows) |
| Unauthorized access prevention (viewer cannot send, operator cannot manage team) | PASS (viewer send → 403; role map enforced in routes) |
| PDF to another Gmail / TXT / Word+Excel / multiple attachments | **NOT TESTED — needs a real authorized Gmail account.** Code path is real (`users.messages.send`, MIME + base64url, 25 MB limit, allowed-type validation — unit-tested for validation), but no real send was performed. |
| Multiple recipients / scheduled email | Code implemented + unit-tested for validation/dedup; **no real send performed** (needs credentials). |
| Failed sending report (per-recipient failed list) | PASS by design (failed/bounced recipients listed at `GET /api/send/bulk/{id}`); no live failure observed without credentials. |
| Scheduled sending with dashboard closed / mobile offline | **NOT TESTED — deployment-dependent** (same as A–C: worker is server-side, but only on a cloud host). |

## What still needs the user's Google credentials
1. Google Cloud project + OAuth client ID/secret + consent screen
   (docs/GOOGLE_OAUTH_SETUP.md) — without these, every Gmail operation
   honestly returns `authorization_required`.
2. Each Gmail owner's individual consent.
3. An `ENCRYPTION_KEY` in `.env` (generated locally, free).
4. A host for 24/7 (free-tier caveats in docs/DEPLOYMENT.md).

## Known limitations
- Not load-tested for 100–500 accounts; single sequential worker + SQLite.
- Role auth is a header stub (Phase 6: real JWT/session auth).
- `datetime.utcnow()` deprecation warnings (cosmetic).
- APScheduler job store is in-memory; persistence comes from the DB schedules
  table (re-synced on worker start) — documented in `scheduler_service.py`.
