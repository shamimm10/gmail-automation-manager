# API Reference — Gmail Automation Manager (v0.2)

Base URL: `http://localhost:8000` · Interactive docs: `/docs`
Auth (prototype): `X-Role: owner|admin|operator|viewer` + `X-Actor: <name>` headers.
Role permissions: owner = all; admin = accounts/queue/rules/gmail/reports/security;
operator = queue/gmail/reports; viewer = reports only. **Real JWT/session auth is a
Phase 6 item — do not expose this API to the open internet without it.**

## Accounts
| Method | Path | Notes |
|---|---|---|
| GET | /api/accounts | list |
| POST | /api/accounts | {email, label?, notes?} — 400 invalid email, 409 duplicate |
| GET/DELETE | /api/accounts/{id} | |
| POST | /api/accounts/import | multipart CSV (email,label,auth_status,notes). Password column → 400 rejected |
| POST | /api/accounts/clear-demo | removes DEMO accounts only |
| GET | /api/overview | dashboard counts |

## OAuth (Google, only)
| Method | Path | Notes |
|---|---|---|
| GET | /api/oauth/authorize?account_id=N | returns Google consent URL |
| GET | /api/oauth/callback?code=…&state=N | exchanges code, stores Fernet-encrypted refresh token |
| GET | /api/oauth/status/{id} | has_encrypted_token, oauth_configured |
| POST | /api/oauth/disconnect/{id} | deletes local token; also revoke at myaccount.google.com/permissions |

## Queue & worker (24/7)
| Method | Path | Notes |
|---|---|---|
| POST | /api/queue/start | creates a run, processes accounts sequentially in a background thread |
| POST | /api/queue/{id}/pause|resume|stop | pause stops after the current account |
| GET | /api/queue/{id}/summary | total/connected/failed/auth_required/completed + completion rate |
| GET | /api/queue/status | latest run + persistent job counts |
| GET | /api/queue/jobs | persistent job_records (max 100) |
| POST | /api/queue/jobs/retry-eligible | re-queues failed jobs once |
| GET | /api/health, /api/health/worker | worker heartbeat + queue stats |
| GET/POST | /api/schedules, /api/schedules/{id}/toggle | DB-persisted schedules |

## Gmail features (honest errors)
| Method | Path | Notes |
|---|---|---|
| GET | /api/gmail/{id}/inbox?q= | 401 authorization_required without a token — never fake mail |
| GET | /api/gmail/{id}/search?sender=&subject=&keyword=&unread_only= | |
| GET | /api/gmail/{id}/monitor | new/unread mail |
| POST | /api/gmail/{id}/labels?name= | create label |
| POST | /api/gmail/{id}/archive | {message_ids, preview_only=true} — preview first |
| POST | /api/gmail/{id}/delete-request | records pending_approval only — **never deletes** |
| GET/POST | /api/gmail/rules | sender_to_label / subject_filter / newsletter_archive |
| POST | /api/gmail/rules/evaluate | {messages, test_mode=true} — new rules run in Test Mode first |
| POST | /api/gmail/exclusions | {pattern, kind} — never auto-archived |

## Send & bulk (B)
| Method | Path | Notes |
|---|---|---|
| POST | /api/send/preview | preview only, nothing sent |
| POST | /api/send/send | owner/admin only, **confirm=true required**; idempotency_key dedupes |
| POST | /api/send/draft | saves local draft + real Gmail draft |
| POST | /api/send/schedule | {scheduled_for ISO} — worker sends it, dashboard may be closed |
| POST | /api/send/test | 1 test email to the sender themselves |
| POST | /api/send/cancel/{id} | cancels unsent mail only |
| GET | /api/send/list | sent/draft/scheduled/failed |
| POST | /api/send/upload | multipart files; allowed types, 25 MB total |
| POST | /api/send/bulk | owner only, consent_confirmed=true required; CSV or recipients list; max 200 |
| POST | /api/send/bulk/{id}/approve | owner only — queues per-recipient jobs |
| POST | /api/send/bulk/{id}/pause | |
| GET | /api/send/bulk, /api/send/bulk/{id} | per-recipient status + failed list |

### Sending limits (Google's, enforced locally — never bypassed)
- Personal Gmail: ~500 messages/day. Workspace: ~2,000/day (plan-dependent).
- Local soft cap per sender: `SEND_DAILY_LIMIT` (default **200**/day).
  Campaigns pause at the cap and resume the next day.
- Throttle: `SEND_PER_MINUTE` (default **10**/min).
- Campaign max: **200 recipients** per campaign.
- 429 / quota errors → exponential backoff; bounces pause the campaign.
- Attachments: PDF, TXT, DOC/DOCX, XLS/XLSX, CSV, PPT/PPTX, JPG/JPEG/PNG, ZIP; 25 MB total.

## Reports, security, admin
| Method | Path | Notes |
|---|---|---|
| GET/POST | /api/reports, /api/reports/generate | daily report (incl. sent_emails count) |
| GET | /api/reports/{date}/csv | CSV export |
| GET | /api/security/checklist/{id} | manual_review / owner_confirmed / attention — never "verified" |
| POST | /api/security/checklist/{id}/{item}/confirm | owner confirmation |
| GET | /api/security/password-change/{id} | owner-action steps + Google security URL |
| GET | /api/admin/health/accounts | per-account health: sync, error, pending/completed, next run |
| GET | /api/admin/costs | hosting cost estimates with free-tier caveats |
| GET | /api/admin/quota | API usage today + send limits |
| GET/POST | /api/admin/maintenance | worker pause toggle (DB-persisted) |
| GET | /api/admin/resources | disk / load (stdlib) |
| GET | /api/admin/export/{id} | user data export (token value never exported) |
| DELETE | /api/admin/remove-account/{id} | full removal; also revoke at Google |
| GET | /api/activity, /api/notifications | audit log / dashboard notifications |
| GET/POST | /api/team | roles: owner/admin/operator/viewer |
