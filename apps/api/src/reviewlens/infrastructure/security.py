from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_PASSWORD_HASHER = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=4,
    hash_len=32,
    salt_len=16,
)


def hash_password(password: str) -> str:
    return _PASSWORD_HASHER.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _PASSWORD_HASHER.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    try:
        return bool(_PASSWORD_HASHER.check_needs_rehash(password_hash))
    except (InvalidHashError, ValueError):
        return True


def generate_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def tokens_equal(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def derive_idempotency_key(*parts: str) -> str:
    joined = "|".join(parts)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def sign_payload(payload: dict[str, Any], key: str) -> str:
    body = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    signature = hmac.new(key.encode("utf-8"), body, hashlib.sha256).digest()
    return f"{_b64(body)}.{_b64(signature)}"


def verify_signed_payload(token: str, key: str) -> dict[str, Any] | None:
    try:
        body_b64, sig_b64 = token.split(".", 1)
        body = _unb64(body_b64)
        signature = _unb64(sig_b64)
    except (ValueError, TypeError):
        return None
    expected = hmac.new(key.encode("utf-8"), body, hashlib.sha256).digest()
    if not hmac.compare_digest(signature, expected):
        return None
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    return payload


def create_preview_token(
    *,
    key: str,
    user_id: uuid.UUID,
    workspace_id: uuid.UUID,
    run_id: uuid.UUID,
    head_sha: str,
    policy_digest: str,
    selected_fingerprints: list[str],
    ttl_seconds: int,
) -> tuple[str, dict[str, Any]]:
    now = datetime.now(UTC)
    exp = now + timedelta(seconds=ttl_seconds)
    selection_digest = derive_idempotency_key(
        *sorted(selected_fingerprints), run_id.hex, head_sha, policy_digest
    )
    payload = {
        "typ": "publication_preview",
        "nonce": uuid.uuid4().hex,
        "sub": str(user_id),
        "wid": str(workspace_id),
        "run": str(run_id),
        "head": head_sha,
        "policy": policy_digest,
        "sel": selection_digest,
        "fps": sorted(selected_fingerprints),
        "n": len(selected_fingerprints),
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    return sign_payload(payload, key), payload


def verify_preview_token(token: str, key: str, now: datetime | None = None) -> dict[str, Any] | None:
    payload = verify_signed_payload(token, key)
    if payload is None or payload.get("typ") != "publication_preview":
        return None
    current = now or datetime.now(UTC)
    exp = payload.get("exp")
    if not isinstance(exp, int) or int(current.timestamp()) >= exp:
        return None
    return payload
