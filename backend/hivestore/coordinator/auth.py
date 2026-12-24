"""Password hashing (scrypt, per-user salt) and JWT helpers."""

from __future__ import annotations

import hashlib
import hmac
import os
import time
from typing import Any

import jwt

_N, _R, _P = 2**14, 8, 1


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${_N}${_R}${_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt_hex, digest_hex = stored.split("$")
        digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), n=int(n), r=int(r), p=int(p), dklen=32)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), digest_hex)


def issue_token(secret: str, ttl: int, user: dict[str, Any], purpose: str = "access", **extra: Any) -> str:
    now = int(time.time())
    claims = {
        "sub": str(user["id"]),
        "usr": user["username"],
        "adm": bool(user["is_admin"]),
        "pur": purpose,
        "iat": now,
        "exp": now + ttl,
        **extra,
    }
    return jwt.encode(claims, secret, algorithm="HS256")


def decode_token(secret: str, token: str, purpose: str = "access") -> dict[str, Any] | None:
    try:
        claims = jwt.decode(token, secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    return claims if claims.get("pur") == purpose else None
