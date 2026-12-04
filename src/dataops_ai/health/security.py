"""Credential generation and verification without retaining bearer secrets."""

import base64
import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from uuid import UUID

TOKEN = re.compile(r"^dhc_([0-9a-f-]{36})_([A-Za-z0-9_-]{32,128})$")


def _digest(value: str, pepper: str) -> bytes:
    return hmac.new(pepper.encode(), value.encode(), hashlib.sha256).digest()


def verifier(value: str, pepper: str) -> str:
    return base64.urlsafe_b64encode(_digest(value, pepper)).decode().rstrip("=")


def matches(value: str, expected: str, pepper: str) -> bool:
    return hmac.compare_digest(verifier(value, pepper), expected)


def enrollment_code() -> str:
    return secrets.token_urlsafe(24)


def device_token(device_id: UUID) -> str:
    return f"dhc_{device_id}_{secrets.token_urlsafe(48)}"


@dataclass(frozen=True)
class ParsedToken:
    device_id: UUID
    token: str


def parse_device_token(value: str) -> ParsedToken | None:
    match = TOKEN.fullmatch(value)
    if match is None:
        return None
    try:
        device_id = UUID(match.group(1))
    except ValueError:
        return None
    return ParsedToken(device_id, value)
