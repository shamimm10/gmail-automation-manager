"""Gmail Automation Manager — FastAPI app.

Run:  uvicorn backend.app:app --host 127.0.0.1 --port 8000 --reload
Docs: http://localhost:8000/docs
Dashboard: served at / (frontend/index.html)

24/7 note: this API process is the control plane. The autonomous work
runs in worker/worker.py (separate process, same DB). Starting the API
alone does NOT run scheduled automation — start the worker too
(see README / docker-compose.yml, which starts both).
"""
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from .database import init_db
from .routes import accounts, admin, gmail, misc, oauth, queue, reports, schedules, security, send

app = FastAPI(title="Gmail Automation Manager", version="0.2.0",
              description="Gmail automation via Google OAuth 2.0 only. No passwords, no automated login.")

init_db()

app.include_router(accounts.router)
app.include_router(queue.router)
app.include_router(gmail.router)
app.include_router(send.router)
app.include_router(admin.router)
app.include_router(oauth.router)
app.include_router(reports.router)
app.include_router(security.router)
app.include_router(schedules.router)
app.include_router(misc.router)

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")


@app.get("/api")
def api_root():
    return {"service": "gmail-automation-manager", "version": "0.2.0",
            "docs": "/docs", "dashboard": "/"}
