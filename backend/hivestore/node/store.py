"""On-disk chunk store used by a storage node.

Chunks are content-addressed: the file name *is* the SHA-256 of the bytes, so a node can
verify its own data at any time (scrubbing) without asking the coordinator.
"""

from __future__ import annotations

import os
import time
import uuid
from pathlib import Path

from hivestore.common import is_valid_hash, sha256_hex


class ChunkStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, chunk_id: str) -> Path:
        if not is_valid_hash(chunk_id):
            raise ValueError("invalid chunk id")
        return self.root / chunk_id[:2] / chunk_id

    def put(self, chunk_id: str, data: bytes) -> None:
        if sha256_hex(data) != chunk_id:
            raise ValueError("checksum mismatch")
        path = self._path(chunk_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".tmp-{uuid.uuid4().hex}")
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)  # atomic: readers never see a half-written chunk

    def get(self, chunk_id: str) -> bytes | None:
        try:
            return self._path(chunk_id).read_bytes()
        except FileNotFoundError:
            return None

    def delete(self, chunk_id: str) -> bool:
        try:
            self._path(chunk_id).unlink()
            return True
        except FileNotFoundError:
            return False

    def _files(self):
        for sub in self.root.iterdir():
            if sub.is_dir():
                for f in sub.iterdir():
                    if is_valid_hash(f.name):
                        yield f

    def usage(self) -> tuple[int, int]:
        count = total = 0
        for f in self._files():
            count += 1
            total += f.stat().st_size
        return count, total

    def scrub(self) -> tuple[list[tuple[str, float]], list[str]]:
        """Re-hash every chunk. Returns ([(chunk_id, age_seconds)], [corrupt chunk ids])."""
        present: list[tuple[str, float]] = []
        corrupt: list[str] = []
        now = time.time()
        for f in self._files():
            present.append((f.name, max(0.0, now - f.stat().st_mtime)))
            if sha256_hex(f.read_bytes()) != f.name:
                corrupt.append(f.name)
        return present, corrupt

    def corrupt(self, chunk_id: str) -> bool:
        """Chaos helper: flip one byte on disk without touching the file name."""
        path = self._path(chunk_id)
        if not path.exists():
            return False
        raw = bytearray(path.read_bytes())
        if not raw:
            return False
        raw[0] ^= 0xFF
        path.write_bytes(bytes(raw))
        return True

    def any_chunk(self) -> str | None:
        for f in self._files():
            return f.name
        return None
