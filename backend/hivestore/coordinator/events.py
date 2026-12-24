"""In-process event bus. Everything interesting (placement, failure, repair...) is published here
and streamed to dashboards over WebSocket."""

from __future__ import annotations

import asyncio
import itertools
import time
from collections import deque
from collections.abc import Callable
from typing import Any


class EventBus:
    def __init__(self, clock: Callable[[], float] = time.time, history: int = 300) -> None:
        self._clock = clock
        self._ids = itertools.count(1)
        self._recent: deque[dict[str, Any]] = deque(maxlen=history)
        self._subs: set[asyncio.Queue[dict[str, Any]]] = set()

    def emit(self, type_: str, msg: str = "", owner: int | None = None, **data: Any) -> dict[str, Any]:
        """`owner` restricts delivery to that user (and admins); None means cluster-wide."""
        event = {"id": next(self._ids), "ts": self._clock(), "type": type_, "msg": msg, "owner": owner, "data": data}
        self._recent.append(event)
        for q in list(self._subs):
            if q.qsize() < 1000:
                q.put_nowait(event)
        return event

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        return list(self._recent)[-limit:]

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._subs.discard(q)
