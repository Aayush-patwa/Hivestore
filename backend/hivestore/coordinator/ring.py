"""Consistent-hash ring with virtual nodes.

Every physical node owns `vnodes` points on a 64-bit ring. A chunk (already a SHA-256) lands at
the position of its first 8 bytes and is stored on the next N *distinct* nodes clockwise.
Adding a node therefore only steals the arcs next to its own points (~1/N of the keys) instead
of reshuffling everything like `hash(key) % num_nodes` would.
"""

from __future__ import annotations

import hashlib
from bisect import bisect_left
from collections.abc import Iterable

RING_SIZE = 2**64


def chunk_position(chunk_id: str) -> int:
    return int(chunk_id[:16], 16)


def _token(node_id: str, i: int) -> int:
    return int(hashlib.sha256(f"{node_id}#{i}".encode()).hexdigest()[:16], 16)


class HashRing:
    def __init__(self, vnodes: int = 64) -> None:
        self.vnodes = vnodes
        self._points: list[tuple[int, str]] = []
        self._keys: list[int] = []

    @property
    def nodes(self) -> set[str]:
        return {n for _, n in self._points}

    def add_node(self, node_id: str) -> None:
        if node_id in self.nodes:
            return
        self._points.extend((_token(node_id, i), node_id) for i in range(self.vnodes))
        self._points.sort()
        self._keys = [p for p, _ in self._points]

    def remove_node(self, node_id: str) -> None:
        self._points = [(p, n) for p, n in self._points if n != node_id]
        self._keys = [p for p, _ in self._points]

    def lookup(self, chunk_id: str, n: int, allowed: Iterable[str] | None = None) -> list[str]:
        """First `n` distinct nodes clockwise from the chunk's position (optionally filtered)."""
        if not self._keys:
            return []
        allow = None if allowed is None else set(allowed)
        start = bisect_left(self._keys, chunk_position(chunk_id)) % len(self._keys)
        out: list[str] = []
        for step in range(len(self._points)):
            node = self._points[(start + step) % len(self._points)][1]
            if node in out or (allow is not None and node not in allow):
                continue
            out.append(node)
            if len(out) == n:
                break
        return out

    def tokens(self) -> list[tuple[float, str]]:
        """Ring points as (position in [0,1), node) for the dashboard."""
        return [(p / RING_SIZE, n) for p, n in self._points]
