"""Initialise DB from db/schema.sql + create default schedules + seed demo (optional)."""
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.config import DATA_DIR  # noqa: E402

DB = DATA_DIR / "gmail_manager.db"


def main(seed_demo: bool = False):
    DATA_DIR.mkdir(exist_ok=True)
    # 1) SQLAlchemy create_all — the authoritative table definitions
    #    (models.py), so new columns are always present on a fresh DB.
    from backend.database import init_db as _sa_init
    _sa_init()
    con = sqlite3.connect(DB)
    # 2) Run db/schema.sql statement-by-statement for defaults / seed data.
    #    Strip full-line comments first, so a comment preceding a statement
    #    does not cause the whole statement to be skipped; ALTER TABLE ...
    #    ADD COLUMN stays idempotent (duplicate-column errors ignored).
    cleaned = "\n".join(
        line for line in (ROOT / "db" / "schema.sql").read_text().splitlines()
        if not line.strip().startswith("--")
    )
    for stmt in cleaned.split(";"):
        stmt = stmt.strip()
        if not stmt:
            continue
        try:
            con.execute(stmt)
        except sqlite3.OperationalError as e:
            if "duplicate column" not in str(e) and "already exists" not in str(e):
                raise
    if seed_demo:
        import csv
        with open(ROOT / "db" / "seed_demo.csv", newline="") as f:
            for row in csv.DictReader(f):
                con.execute(
                    "INSERT OR IGNORE INTO accounts (email,label,auth_status,notes,is_demo,pending_tasks,completed_tasks,created_at,updated_at) VALUES (?,?,?,?,1,0,0,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)",
                    (row["email"], row["label"], row["auth_status"], row["notes"]),
                )
                aid = con.execute("SELECT id FROM accounts WHERE email=?", (row["email"],)).fetchone()[0]
                for item in ["password_review", "two_step_verification_review", "recovery_email_review",
                             "recovery_phone_review", "recent_security_activity_review",
                             "suspicious_activity_attention", "account_owner_confirmation"]:
                    con.execute("INSERT OR IGNORE INTO security_checklist (account_id,item,status) VALUES (?,?, 'manual_review')",
                                (aid, item))
    con.commit()
    print(f"DB ready at {DB} (demo seeded: {seed_demo})")


if __name__ == "__main__":
    main(seed_demo="--demo" in sys.argv)
