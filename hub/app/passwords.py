"""Password hashing (argon2id) and the password policy of local Hub accounts."""

from __future__ import annotations

import re
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import HTTPException

# argon2id, parameters of the library's defaults (RFC 9106's second recommended option)
_hasher = PasswordHasher()

MIN_PASSWORD = 12

# the passwords a guesser tries first; the policy rejects them whatever the account is
WEAK_PASSWORDS = {
    "password",
    "passw0rd",
    "password1",
    "password12",
    "password123",
    "password1234",
    "password12345",
    "password123456",
    "qwerty",
    "qwerty12",
    "qwerty123",
    "qwerty1234",
    "qwerty12345",
    "qwerty123456",
    "qwertyuiop",
    "123456",
    "1234567",
    "12345678",
    "123456789",
    "1234567890",
    "12345678901",
    "123456789012",
    "1234567890123",
    "admin",
    "admin123",
    "admin1234",
    "administrator",
    "iloveyou",
    "letmein",
    "welcome",
    "monkey",
    "dragon",
    "football",
    "weaver",
    "weaver1234",
    "weaver2026",
    "weaver-password",
    "changeme",
    "change-me",
}

# a fixed argon2id hash of a random secret: verifying against it equalizes timing for unknown accounts
_DUMMY_SECRET = secrets.token_urlsafe(32)
DUMMY_HASH = _hasher.hash(_DUMMY_SECRET)


def hash_password(password: str) -> str:
    """The argon2id hash of the password: the only form the Hub ever stores."""
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    """True when the password matches the stored argon2id hash; a broken or empty hash never matches."""
    if not password_hash:
        return False
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def verify_password_or_dummy(password_hash: str | None, password: str) -> bool:
    """Always spends one argon2 verification (dummy hash when there is no real hash)."""
    if not password_hash:
        try:
            _hasher.verify(DUMMY_HASH, password)
        except (VerificationError, InvalidHashError):
            pass
        return False
    return verify_password(password_hash, password)


def needs_rehash(password_hash: str | None) -> bool:
    if not password_hash:
        return False
    return _hasher.check_needs_rehash(password_hash)


def check_password_policy(username: str, password: str, email: str | None = None) -> None:
    """Raises 400 with a Russian message when the password is too weak for a Hub account."""
    if len(password) < MIN_PASSWORD:
        raise HTTPException(400, f"Пароль — не короче {MIN_PASSWORD} символов")
    lowered = password.strip().lower()
    if lowered in WEAK_PASSWORDS:
        raise HTTPException(400, "Такой пароль слишком простой: выберите другой")
    if lowered == username.strip().lower():
        raise HTTPException(400, "Пароль не должен совпадать с именем пользователя")
    if email:
        local = email.split("@", 1)[0].strip().lower()
        if local and lowered == local:
            raise HTTPException(400, "Пароль не должен совпадать с адресом почты")
    if not re.search(r"[^\d]", password):
        raise HTTPException(400, "Пароль не должен состоять только из цифр")
