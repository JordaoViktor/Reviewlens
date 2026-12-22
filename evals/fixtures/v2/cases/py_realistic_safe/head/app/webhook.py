"""Sanitized realistic webhook verification pattern (no real secrets)."""
import hashlib
import hmac
import json


def verify_signature(secret: bytes, body: bytes, supplied: str) -> bool:
    expected = hmac.new(secret, body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, supplied)


def parse_event(body: bytes) -> dict:
    data = json.loads(body.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("event must be an object")
    return data
