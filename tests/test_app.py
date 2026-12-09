"""Tests — run: .venv/bin/python -m pytest tests/ -v
Uses a temp SQLite DB (TEST_DATABASE_URL) so real data is never touched.
No Google credentials are needed: Gmail calls without a token must return
authorization_required, and that behaviour is itself tested.
"""
import os
import sys
from pathlib import Path

# Generate a valid Fernet key for tests (test-only, never used in production):
from cryptography.fernet import Fernet
os.environ["ENCRYPTION_KEY"] = Fernet.generate_key().decode()
os.environ["DATABASE_URL"] = "sqlite:////tmp/gmail_manager_test.db"
os.environ["JOB_BACKOFF_SECONDS"] = "0,0,0"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

DB = Path("/tmp/gmail_manager_test.db")


@pytest.fixture(autouse=True)
def fresh_db():
    # Dispose pooled SQLite connections BEFORE unlinking, or the pool keeps
    # a handle to the deleted file and later writes fail with "readonly database".
    from backend.database import engine, init_db
    engine.dispose()
    if DB.exists():
        DB.unlink()
    init_db()
    yield
    engine.dispose()
    if DB.exists():
        DB.unlink()


@pytest.fixture()
def client():
    from backend.app import app
    return TestClient(app)


def test_csv_import_validates_and_dedupes(client):
    csv_text = ("email,label,auth_status,notes\n"
                "alice@example.com,Alice,authorization_required,hi\n"
                "alice@example.com,Alice,authorization_required,dup\n"
                "not-an-email,Bad,,bad\n")
    r = client.post("/api/accounts/import", files={"file": ("a.csv", csv_text, "text/csv")})
    assert r.status_code == 200
    d = r.json()
    assert d["counts"] == {"created": 1, "duplicates": 1, "invalid": 1}
    assert client.get("/api/accounts").json()[0]["email"] == "alice@example.com"


def test_csv_with_password_column_rejected(client):
    r = client.post("/api/accounts/import",
                    files={"file": ("a.csv", "email,password\nx@example.com,secret\n", "text/csv")})
    assert r.status_code == 400


def test_gmail_without_token_is_authorization_required(client):
    client.post("/api/accounts", json={"email": "a@example.com"})
    r = client.get("/api/gmail/1/inbox")
    assert r.status_code == 401
    assert "authorization_required" in r.text


def test_queue_run_marks_auth_required_and_summarises(client):
    for e in ("a@example.com", "b@example.com"):
        client.post("/api/accounts", json={"email": e})
    r = client.post("/api/queue/start")
    assert r.status_code == 200
    run_id = r.json()["run_id"]
    import time
    for _ in range(50):
        s = client.get(f"/api/queue/{run_id}/summary").json()
        if s["status"] == "completed":
            break
        time.sleep(0.1)
    assert s["total_accounts"] == 2
    assert s["authorization_required"] == 2
    assert s["completed_tasks"] == 0
    assert s["queue_completion_rate"] == 1.0


def test_daily_report_after_queue(client):
    client.post("/api/accounts", json={"email": "a@example.com"})
    client.post("/api/queue/start")
    r = client.post("/api/reports/generate")
    assert r.status_code == 200
    assert r.json()["total_accounts"] == 1
    assert r.json()["authorization_required"] == 1


def test_rules_never_archive_important_and_test_mode(client):
    client.post("/api/gmail/rules", json={"name": "News", "rule_type": "newsletter_archive", "sender": "news"})
    r = client.post("/api/gmail/rules/evaluate", json={
        "messages": [{"id": "m1", "from": "news@example.com", "subject": "Newsletter", "is_important": True},
                     {"id": "m2", "from": "news@example.com", "subject": "Newsletter", "is_important": False}],
        "test_mode": True})
    actions = r.json()["actions"]
    assert len(actions) == 1 and actions[0]["message"]["id"] == "m2"
    assert actions[0]["test_mode"] is True


def test_rules_dedup_processed_message(client):
    from backend.database import SessionLocal
    from backend.models import ProcessedMessage
    client.post("/api/gmail/rules", json={"name": "L", "rule_type": "sender_to_label", "sender": "a@", "target_label": "X"})
    db = SessionLocal()
    db.add(ProcessedMessage(gmail_message_id="m1", rule_id=1, account_id=1, action="apply_label"))
    db.commit()
    db.close()
    r = client.post("/api/gmail/rules/evaluate", json={
        "messages": [{"id": "m1", "from": "a@example.com", "subject": "hi"}]})
    assert r.json()["actions"] == []


def test_send_without_token_is_authorization_required(client):
    client.post("/api/accounts", json={"email": "a@example.com"})
    r = client.post("/api/send/send", json={"account_id": 1, "to": ["b@example.com"],
                                            "subject": "hi", "body": "hello", "confirm": True})
    assert r.status_code == 401


def test_send_requires_confirm(client):
    client.post("/api/accounts", json={"email": "a@example.com"})
    r = client.post("/api/send/send", json={"account_id": 1, "to": ["b@example.com"],
                                            "subject": "hi", "body": "hello"})
    assert r.status_code == 400


def test_bulk_campaign_max_200_and_consent(client):
    client.post("/api/accounts", json={"email": "a@example.com"})
    # No OAuth token yet -> 401 authorization_required (correct: no fake send).
    # The 200-recipient cap is enforced in bulk_send.create_campaign:
    from backend.database import SessionLocal
    from backend.services.bulk_send import create_campaign
    db = SessionLocal()
    recips = [{"email": f"u{i}@example.com"} for i in range(201)]
    with pytest.raises(ValueError, match="200"):
        create_campaign(db, 1, "Big", "s", "b", recips)
    db.close()
    r2 = client.post("/api/send/bulk", json={"account_id": 1, "name": "Small", "subject": "s",
                                             "body": "b", "recipients": [{"email": "u@example.com"}]})
    assert r2.status_code == 400  # consent not confirmed


def test_bulk_csv_duplicate_detection(client):
    from backend.services.bulk_send import parse_recipient_csv
    valid, dupes, invalid = parse_recipient_csv("email,name\na@example.com,A\nA@example.com,A2\nbad,B\n")
    assert [v["email"] for v in valid] == ["a@example.com"]
    assert dupes == ["a@example.com"]
    assert invalid == ["bad"]


def test_worker_restart_recovers_stuck_job(client):
    from backend.database import SessionLocal
    from backend.models import JobRecord
    from backend.services import job_queue
    job_queue.enqueue("daily_report")
    db = SessionLocal()
    job = db.query(JobRecord).first()
    job.status = "running"  # simulate a killed worker (stuck >10 min ago)
    from datetime import datetime, timedelta
    job.updated_at = datetime.utcnow() - timedelta(minutes=20)
    db.commit()
    db.close()
    assert job_queue.recover_stuck_jobs() == 1
    db = SessionLocal()
    assert db.query(JobRecord).first().status == "pending"
    db.close()


def test_job_dedup(client):
    from backend.services import job_queue
    j1 = job_queue.enqueue("daily_report")
    j2 = job_queue.enqueue("daily_report")
    assert j1.id == j2.id


def test_maintenance_toggle_and_health(client):
    assert client.get("/api/health").json()["status"] == "ok"
    r = client.post("/api/admin/maintenance", json={"enabled": True})
    assert r.json()["maintenance_mode"] == "on"
    assert client.get("/api/admin/maintenance").json()["maintenance_mode"] == "on"


def test_unauthorized_role_cannot_send(client):
    r = client.post("/api/send/send", json={"account_id": 1, "to": ["b@example.com"],
                                            "subject": "hi", "body": "x", "confirm": True},
                    headers={"X-Role": "viewer"})
    assert r.status_code == 403
