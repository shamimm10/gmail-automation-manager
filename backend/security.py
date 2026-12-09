"""Encrypted vault — Fernet (AES-128-CBC + HMAC) for OAuth refresh tokens.

Rules enforced here, not just documented:
- Key comes ONLY from the ENCRYPTION_KEY env var. Never hard-coded, never in logs.
- No plaintext passwords are ever stored. This module stores OAuth tokens only.
- A token that cannot be decrypted is treated as invalid_config, never retried blindly.
"""
import base64
import os

from cryptography.fernet import Fernet, InvalidToken

from .config import ENCRYPTION_KEY

CHECKLIST_ITEMS = [
    "password_review",
    "two_step_verification_review",
    "recovery_email_review",
    "recovery_phone_review",
    "recent_security_activity_review",
    "suspicious_activity_attention",
    "account_owner_confirmation",
]


def _fernet() -> Fernet:
    key = ENCRYPTION_KEY or os.getenv("ENCRYPTION_KEY", "")
    if not key:
        raise RuntimeError(
            "ENCRYPTION_KEY is not set. Generate one with: "
            "python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\" "
            "and put it in .env — never in code."
        )
    # Accept a raw Fernet key (44-char base64) as-is.
    return Fernet(key.encode())


def encrypt_token(plaintext: str) -> str:
    """Encrypt an OAuth refresh token. Returns a UTF-8 string for DB storage."""
    return _fernet().encrypt(plaintext.encode()).decode()


def decrypt_token(ciphertext: str) -> str:
    """Decrypt a stored token. Raises ValueError (not the raw token) on failure."""
    try:
        return _fernet().decrypt(ciphertext.encode()).decode()
    except (InvalidToken, ValueError, base64.binascii.Error) as exc:
        raise ValueError("Stored token could not be decrypted — treat as invalid_config.") from exc


def generate_key() -> str:
    return Fernet.generate_key().decode()
