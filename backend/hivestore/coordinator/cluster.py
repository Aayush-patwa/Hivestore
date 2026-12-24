"""Cluster membership, health monitoring and the HTTP client used to talk to storage nodes."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

from hivestore.common import TOKEN_HEADER
from hivestore.coordinator.config import Settings
from hivestore.coordinator.db import Database
from hivestore.coordinator.events import EventBus
from hivestore.coordinator.ring import HashRing


class NodeUnavailable(Exception):
    def __init__(self, node_id: str, reason: str = "") -> None:
        super().__init__(f"{node_id}: {reason}")
        self.node_id = node_id
        self.reason = reason


@dataclass
class NodeState:
    id: str
    url: str
    seq: int = 0
    fail_count: int = 0
    isolated: bool = False  # simulated network partition (coordinator cannot reach it)
    reachable: bool = True
    down_since: float | None = None
    latency_ms: float | None = None  # exponentially weighted moving average of heartbeat RTT
    chunks: int = 0
    bytes: int = 0


class Cluster:
    def __init__(
        self,
        settings: Settings,
        db: Database,
        bus: EventBus,
        http: httpx.AsyncClient,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.settings = settings
        self.db = db
        self.bus = bus
        self.http = http
        self.clock = clock
        self.ring = HashRing(settings.vnodes)
        self.nodes: dict[str, NodeState] = {}
        for node_id, url in settings.node_urls.items():
            db.add_member(node_id, url)
        for m in db.members():
            self._register(m["id"], m["url"], m["seq"])

    # ---- membership -------------------------------------------------------------------
    def _register(self, node_id: str, url: str, seq: int) -> None:
        self.nodes[node_id] = NodeState(id=node_id, url=url, seq=seq)
        self.ring.add_node(node_id)

    def join(self, node_id: str, url: str) -> NodeState:
        self.db.add_member(node_id, url)
        member = next(m for m in self.db.members() if m["id"] == node_id)
        self._register(node_id, url, member["seq"])
        self.bus.emit("node_join", f"{node_id} joined the ring", node=node_id)
        self.bus.emit("state")
        return self.nodes[node_id]

    def reachable_ids(self) -> set[str]:
        return {n.id for n in self.nodes.values() if n.reachable}

    def placement_members(self) -> set[str]:
        """Nodes that should hold data: reachable ones plus those that went down only recently."""
        now = self.clock()
        return {
            n.id
            for n in self.nodes.values()
            if n.reachable or (n.down_since is not None and now - n.down_since <= self.settings.repair_grace)
        }

    def pending_standby(self) -> dict[str, str]:
        return {i: u for i, u in self.settings.standby_urls.items() if i not in self.nodes}

    # ---- reachability bookkeeping -----------------------------------------------------
    def _recompute(self, node: NodeState) -> None:
        reachable = node.fail_count < self.settings.down_after and not node.isolated
        if reachable == node.reachable:
            return
        node.reachable = reachable
        if reachable:
            node.down_since = None
            self.bus.emit("node_up", f"{node.id} is back online", node=node.id)
        else:
            node.down_since = self.clock()
            why = "network partition" if node.isolated else "heartbeat lost"
            self.bus.emit("node_down", f"{node.id} is DOWN ({why})", node=node.id, reason=why)
        self.bus.emit("state")

    def _note_failure(self, node: NodeState) -> None:
        node.fail_count += 1
        self._recompute(node)

    # ---- low-level node RPC -----------------------------------------------------------
    async def call(
        self, node_id: str, method: str, path: str, *, content: bytes | None = None, admin: bool = False
    ) -> httpx.Response:
        node = self.nodes[node_id]
        if node.isolated and not admin:
            raise NodeUnavailable(node_id, "partitioned")
        try:
            resp = await self.http.request(
                method,
                node.url + path,
                content=content,
                headers={TOKEN_HEADER: self.settings.cluster_token},
                timeout=self.settings.node_timeout,
            )
        except httpx.HTTPError as exc:
            if not admin:
                self._note_failure(node)
            raise NodeUnavailable(node_id, type(exc).__name__) from exc
        if resp.status_code >= 500:
            if not admin:
                self._note_failure(node)
            raise NodeUnavailable(node_id, f"HTTP {resp.status_code}")
        return resp

    async def put_chunk(self, node_id: str, chunk_id: str, data: bytes) -> None:
        resp = await self.call(node_id, "PUT", f"/chunks/{chunk_id}", content=data)
        if resp.status_code != 200:
            raise NodeUnavailable(node_id, f"PUT rejected ({resp.status_code})")

    async def get_chunk(self, node_id: str, chunk_id: str) -> bytes | None:
        resp = await self.call(node_id, "GET", f"/chunks/{chunk_id}")
        return resp.content if resp.status_code == 200 else None

    async def delete_chunk(self, node_id: str, chunk_id: str) -> None:
        try:
            await self.call(node_id, "DELETE", f"/chunks/{chunk_id}")
        except NodeUnavailable:
            pass  # orphan sweep will collect it later

    # ---- heartbeat --------------------------------------------------------------------
    async def heartbeat_once(self) -> None:
        await asyncio.gather(*(self._beat(n) for n in list(self.nodes.values())))
        self.bus.emit("heartbeat")

    async def _beat(self, node: NodeState) -> None:
        if node.isolated:
            self._recompute(node)
            return
        started = time.perf_counter()
        try:
            resp = await self.http.get(
                node.url + "/health",
                headers={TOKEN_HEADER: self.settings.cluster_token},
                timeout=self.settings.heartbeat_timeout,
            )
            ok = resp.status_code == 200
            body: dict[str, Any] = resp.json() if ok else {}
        except (httpx.HTTPError, ValueError):
            ok, body = False, {}
        if ok:
            rtt = (time.perf_counter() - started) * 1000
            node.latency_ms = rtt if node.latency_ms is None else 0.7 * node.latency_ms + 0.3 * rtt
            node.chunks, node.bytes = int(body.get("chunks", 0)), int(body.get("bytes", 0))
            node.fail_count = 0
        else:
            node.fail_count += 1
        self._recompute(node)

    # ---- chaos controls ---------------------------------------------------------------
    async def fail_node(self, node_id: str) -> None:
        await self.call(node_id, "POST", "/admin/fail", admin=True)
        self.bus.emit("chaos", f"💥 {node_id} crashed (chaos)", node=node_id)

    async def revive_node(self, node_id: str) -> None:
        await self.call(node_id, "POST", "/admin/revive", admin=True)
        self.bus.emit("chaos", f"🩹 {node_id} restarted (chaos)", node=node_id)
        await self.heartbeat_once()

    async def corrupt_chunk(self, node_id: str) -> str | None:
        candidates = self.db.replicas_on(node_id)
        target = candidates[0] if candidates else None
        suffix = f"?chunk_id={target}" if target else ""
        resp = await self.call(node_id, "POST", "/admin/corrupt" + suffix, admin=True)
        if resp.status_code != 200:
            return None
        chunk_id = resp.json()["corrupted"]
        self.bus.emit("chaos", f"☣ bit-rot injected into {chunk_id[:8]} on {node_id}", node=node_id, hash=chunk_id[:8])
        return chunk_id

    def set_isolated(self, node_ids: set[str]) -> None:
        for node in self.nodes.values():
            node.isolated = node.id in node_ids
            self._recompute(node)
        if node_ids:
            self.bus.emit(
                "partition", f"✂ network partition: {', '.join(sorted(node_ids))} cut off", nodes=sorted(node_ids)
            )
        else:
            self.bus.emit("partition_healed", "🔗 partition healed")
        self.bus.emit("state")
