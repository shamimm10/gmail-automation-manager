# Deployment — 24/7 cloud automation

## The core idea (read this first)
The automation is **server-side only**. There is no browser bot and no local-PC
automation. The worker runs on a server (cloud host), so it keeps working when
your mobile is off, your PC is off, your browser is closed, and you are logged out.
**A local run on your PC is NOT 24/7** — it stops when the PC sleeps/off.
Tests A–C in `docs/TESTING.md` can only pass on a real cloud deployment.

## Option 1 — Docker (recommended, any host)
```bash
cp .env.example .env   # fill GOOGLE_CLIENT_ID/SECRET + ENCRYPTION_KEY
docker compose up -d --build
# api on :8000, worker in the same stack, shared ./data volume
docker compose logs -f worker
```
`restart: unless-stopped` in `docker-compose.yml` = automatic worker restart.
The `./data` volume holds the SQLite DB + queue, so restarts keep pending jobs.

## Option 2 — systemd on a VPS (e.g. Oracle Always Free)
```bash
scp -r . ubuntu@HOST:/opt/gmail-automation-manager
cd /opt/gmail-automation-manager && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env   # fill in
sudo cp scripts/gmail-manager.service /etc/systemd/system/gmail-manager.service
# copy again as gmail-worker.service, changing ExecStart to: python -m worker.worker
sudo systemctl daemon-reload
sudo systemctl enable --now gmail-manager gmail-worker
systemctl status gmail-worker   # Restart=always = auto-restart on crash
```

## Free-cloud options — honest caveats (free ≠ guaranteed 24/7)
| Host | Cost | 24/7? | Caveat |
|---|---|---|---|
| Render free tier | $0 | **No** | Web service sleeps after 15 min idle; background worker is a paid service. Use only for testing the dashboard. |
| Railway trial | $5 credit, then paid | Trial only | Credit runs out; then ~$5+/mo. |
| Oracle Cloud Always Free | $0 | **Yes, if set up** | Ampere A1 VM (up to 4 OCPU / 24 GB, shared) is genuinely always-on and free. Signup + setup is the hardest here; capacity can be limited in some regions. |
| Fly.io free allowance | $0 (allowance) | Mostly | Small VM fits the allowance, but overages are billed — set a spending alert/cap. |
| Paid VPS (~$5/mo) | ~$5 | **Yes** | The honest recommendation for real 24/7 use with 5–10 accounts. |

**Never present a free tier as guaranteed 24/7.** If the host sleeps, the worker
sleeps with it — pending jobs are safe in the DB and resume on wake, but they
do not run while the host is asleep.

## HTTPS (mandatory in production)
- Put the app behind a reverse proxy with TLS (Caddy/NGINX + Let's Encrypt,
  or your host's built-in TLS). The app itself serves HTTP on :8000.
- Set `GOOGLE_REDIRECT_URI=https://YOUR-DOMAIN/api/oauth/callback` to match.

## Migrating off the free tier (SQLite → Redis + PostgreSQL)
The free tier uses SQLite for the queue + data because it needs no extra
service. The queue interface (`backend/services/job_queue.py`: enqueue /
claim_one / finish / recover_stuck_jobs) is shaped like Redis/BullMQ on
purpose, so migration is a backend swap, not a rewrite:
1. Provision PostgreSQL (e.g. Neon/Supabase free tier, or your VPS) and Redis.
2. Set `DATABASE_URL=postgresql://…` (models are PostgreSQL-compatible —
   see `db/schema.sql` notes: SERIAL, TIMESTAMPTZ).
3. Replace `job_queue.py` internals with Redis LPUSH/BRPOP + BullMQ-style
   job records; keep the same function signatures.
4. Raise `WORKER_CONCURRENCY` above 1 only after that swap (SQLite is
   single-writer; concurrent workers on SQLite will contend).

## Backups
```bash
python scripts/backup_db.py   # daily via cron/systemd timer; keeps last 7
```
Backups contain **encrypted** tokens only. The `ENCRYPTION_KEY` is never in
a backup — store it separately (password manager / secret store).

## Scaling 5–10 → 100–500 accounts
- This prototype is **not** load-tested for 100–500 accounts (see TESTING.md).
  It is sequential, one worker, SQLite. For that scale: PostgreSQL + Redis/
  BullMQ, multiple workers, per-account rate-limit buckets, and a load test
  (100 accounts, measure queue time / API quota) before claiming it works.
