"""Small helpers shared by the coordinator and the storage nodes."""

from __future__ import annotations

import hashlib
import re

HASH_RE = re.compile(r"^[0-9a-f]{64}$")
TOKEN_HEADER = "x-cluster-token"


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_valid_hash(value: str) -> bool:
    """Chunk ids are SHA-256 hex digests. Validating them also blocks path traversal."""
    return bool(HASH_RE.match(value))
