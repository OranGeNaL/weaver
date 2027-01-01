"""Signed server candidates: HMAC-SHA256 tokens so a client cannot forge provider URLs or file names."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import datetime, timedelta

from app.config import get_settings
from app.models import utcnow
from app.providers.base import Candidate

TOKEN_TTL = timedelta(hours=24)


class CandidateTokenError(Exception):
    """The candidate token is malformed, forged or expired."""


def _key() -> bytes:
    secret = get_settings().hub_secret_key
    if not secret:
        raise RuntimeError("HUB_SECRET_KEY is not set")
    return hmac.new(secret.encode("utf-8"), b"candidate-token-v1", hashlib.sha256).digest()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign_candidate(candidate: Candidate, now: datetime | None = None) -> str:
    now = now or utcnow()
    payload = candidate.model_dump(mode="json", exclude={"token"})
    payload["exp"] = int((now + TOKEN_TTL).timestamp())
    body = _b64(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(_key(), body.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def verify_candidate_token(token: str, now: datetime | None = None) -> Candidate:
    if not isinstance(token, str) or "." not in token:
        raise CandidateTokenError("Некорректный токен кандидата")
    body, _, sig = token.rpartition(".")
    expected = hmac.new(_key(), body.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected.encode("ascii"), sig.encode("ascii", "ignore")):
        raise CandidateTokenError("Подпись кандидата не сошлась")
    try:
        data = json.loads(_unb64(body))
    except (ValueError, json.JSONDecodeError) as e:
        raise CandidateTokenError("Некорректный токен кандидата") from e
    exp = float(data.pop("exp", 0))
    if exp <= (now or utcnow()).timestamp():
        raise CandidateTokenError("Срок действия кандидата истёк: повторите поиск")
    try:
        return Candidate(**data)
    except Exception as e:
        raise CandidateTokenError("Некорректный токен кандидата") from e


def with_token(candidate: Candidate) -> Candidate:
    return candidate.model_copy(update={"token": sign_candidate(candidate)})
