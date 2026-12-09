"""DB + token backup — A4 reliability.

- Copies data/gmail_manager.db (+ scheduler.db) to backups/YYYY-MM-DD_HHMMSS/.
- Tokens are backed up ONLY in their encrypted (Fernet) form — the backup
  contains no plaintext secrets. The ENCRYPTION_KEY is NOT backed up here;
  store it separately (password manager / cloud secret store). Without the
  key, a token backup is useless to an attacker — and to you, so keep the
  key safe in a second place.
- Keeps the last 7 backups, deletes older ones.
Run: python scripts/backup_db.py   (or daily via cron/systemd timer)
"""
import shutil
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
BACKUPS = ROOT / "backups"


def main():
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    dest = BACKUPS / stamp
    dest.mkdir(parents=True, exist_ok=True)
    copied = []
    for name in ("gmail_manager.db", "scheduler.db"):
        src = DATA / name
        if src.exists():
            shutil.copy2(src, dest / name)
            copied.append(name)
    # Prune: keep last 7
    for old in sorted(BACKUPS.iterdir(), reverse=True)[7:]:
        shutil.rmtree(old, ignore_errors=True)
    print(f"Backup -> {dest}: {copied or 'nothing to copy (no DB yet)'}")
    print("Reminder: ENCRYPTION_KEY is NOT in this backup. Store it separately.")


if __name__ == "__main__":
    main()
