"""Data path: chunked uploads with quorum writes, verified reads with replica failover."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from typing import TYPE_CHECKING

from hivestore.common import sha256_hex
from hivestore.coordinator.cluster import Cluster, NodeUnavailable
from hivestore.coordinator.coldstore import ColdStore
from hivestore.coordinator.config import Settings
from hivestore.coordinator.db import ChunkInfo, Database
from hivestore.coordinator.events import EventBus
from hivestore.coordinator.ring import RING_SIZE, chunk_position

if TYPE_CHECKING:
    from hivestore.coordinator.maintenance import Maintenance


class QuorumError(Exception):
    """Not enough replicas acknowledged a write, so we refuse to claim it is durable."""


class ChunkUnavailable(Exception):
    pass


class StorageService:
    def __init__(
        self,
        cluster: Cluster,
        db: Database,
        bus: EventBus,
        cold: ColdStore,
        settings: Settings,
        clock: Callable[[], float],
    ) -> None:
        self.cluster, self.db, self.bus, self.cold, self.settings, self.clock = cluster, db, bus, cold, settings, clock
        self.maintenance: Maintenance | None = None  # injected after construction (mutual dependency)

    # ---- write path -------------------------------------------------------------------
    async def upload(self, owner_id: int, name: str, n: int, w: int, stream: AsyncIterator[bytes]) -> dict:
        if not (1 <= n <= len(self.cluster.nodes)) or not (1 <= w <= n):
            raise ValueError(f"need 1 <= W <= N <= {len(self.cluster.nodes)}")
        up = len(self.cluster.reachable_ids())
        if up < w:
            raise QuorumError(f"only {up} node(s) reachable, write quorum W={w} cannot be met")

        csz = self.settings.chunk_size
        buf = bytearray()
        infos: list[ChunkInfo] = []
        try:
            async for part in stream:
                buf.extend(part)
                while len(buf) >= csz:
                    data = bytes(buf[:csz])
                    del buf[:csz]
                    infos.append(await self._write_chunk(data, n, w, owner_id))
            if buf:
                infos.append(await self._write_chunk(bytes(buf), n, w, owner_id))
        except QuorumError as exc:
            self.bus.emit("upload_failed", f"✖ upload of {name} rejected: {exc}", owner=owner_id)
            raise

        file_id = self.db.commit_upload(owner_id, name, n, w, csz, infos)
        new_bytes = sum(c.size for c in infos if not c.deduped)
        deduped = sum(1 for c in infos if c.deduped)
        self.bus.emit(
            "upload_done",
            f"⬆ {name}: {len(infos)} chunks ({deduped} deduplicated), N={n} W={w}",
            owner=owner_id,
            file_id=file_id,
        )
        self.bus.emit("state")
        return {
            "id": file_id,
            "name": name,
            "size": sum(c.size for c in infos),
            "chunks": len(infos),
            "deduped_chunks": deduped,
            "new_bytes": new_bytes,
            "n": n,
            "w": w,
        }

    async def _write_chunk(self, data: bytes, n: int, w: int, owner_id: int) -> ChunkInfo:
        chunk_id = sha256_hex(data)
        reach = self.cluster.reachable_ids()
        existing = self.db.get_chunk(chunk_id)
        if existing and existing["refcount"] > 0:
            if existing["tier"] == "cold":
                return ChunkInfo(chunk_id, len(data), n, [], deduped=True, tier="cold")
            live = [r for r in self.db.replicas_of(chunk_id) if r in reach]
            if len(live) >= w:
                self.bus.emit(
                    "chunk_placed",
                    "",
                    owner=owner_id,
                    hash=chunk_id[:8],
                    pos=_pos(chunk_id),
                    replicas=live,
                    deduped=True,
                )
                return ChunkInfo(chunk_id, len(data), n, live, deduped=True)

        targets = self.cluster.ring.lookup(chunk_id, n, allowed=reach)
        if len(targets) < w:
            raise QuorumError(f"only {len(targets)} node(s) available for chunk {chunk_id[:8]} (need W={w})")
        results = await asyncio.gather(
            *(self.cluster.put_chunk(t, chunk_id, data) for t in targets), return_exceptions=True
        )
        acked = [t for t, r in zip(targets, results, strict=True) if not isinstance(r, BaseException)]
        if len(acked) < w:
            raise QuorumError(f"chunk {chunk_id[:8]}: {len(acked)}/{w} acks (N={n})")
        self.bus.emit(
            "chunk_placed", "", owner=owner_id, hash=chunk_id[:8], pos=_pos(chunk_id), replicas=acked, deduped=False
        )
        return ChunkInfo(chunk_id, len(data), n, acked)

    # ---- read path --------------------------------------------------------------------
    async def fetch_verified(
        self, chunk_id: str, holders: list[str], failovers: list[tuple[str, str, float]] | None = None
    ) -> bytes | None:
        """Try replicas fastest-first; drop any that are missing or fail the checksum."""
        order = sorted(
            (h for h in holders if h in self.cluster.nodes and self.cluster.nodes[h].reachable),
            key=lambda h: self.cluster.nodes[h].latency_ms or 0.0,
        )
        skipped = [h for h in holders if h not in order]  # holders we already know are unreachable
        for rank, node_id in enumerate(order):
            try:
                data = await self.cluster.get_chunk(node_id, chunk_id)
            except NodeUnavailable:
                continue
            if data is None:
                self.db.remove_replica(chunk_id, node_id)
                self.bus.emit(
                    "replica_missing", f"{node_id} lost chunk {chunk_id[:8]}", node=node_id, hash=chunk_id[:8]
                )
                continue
            if sha256_hex(data) != chunk_id:
                await self.report_bad_replica(node_id, chunk_id, "checksum mismatch on read")
                continue
            if failovers is not None and (rank > 0 or skipped):
                failovers.append((node_id, chunk_id[:8], _pos(chunk_id)))
            return data
        return None

    async def report_bad_replica(self, node_id: str, chunk_id: str, why: str) -> None:
        self.db.remove_replica(chunk_id, node_id)
        await self.cluster.delete_chunk(node_id, chunk_id)
        self.bus.emit(
            "corruption",
            f"☣ {why}: chunk {chunk_id[:8]} on {node_id} discarded",
            node=node_id,
            hash=chunk_id[:8],
            pos=_pos(chunk_id),
        )
        self.bus.emit("state")

    async def read_chunk(self, chunk_id: str, failovers: list[tuple[str, str, float]] | None = None) -> bytes:
        row = self.db.get_chunk(chunk_id)
        if row is None:
            raise ChunkUnavailable(chunk_id)
        if row["tier"] == "cold":
            data = await self.cold.get(chunk_id)
            if data is None or sha256_hex(data) != chunk_id:
                raise ChunkUnavailable(chunk_id)
            if self.maintenance:
                await self.maintenance.promote(row, data)
            return data
        data = await self.fetch_verified(chunk_id, self.db.replicas_of(chunk_id), failovers)
        if data is None:
            raise ChunkUnavailable(chunk_id)
        self.db.touch_chunk(chunk_id)
        return data

    def availability(self, file_id: int) -> tuple[int, int]:
        """(readable chunks, total chunks) judged from metadata + current node reachability."""
        reach = self.cluster.reachable_ids()
        chunks = self.db.file_chunks(file_id)
        ok = sum(1 for c in chunks if c["tier"] == "cold" or any(r in reach for r in self.db.replicas_of(c["hash"])))
        return ok, len(chunks)

    async def download_stream(self, file: dict, owner_id: int) -> AsyncIterator[bytes]:
        chunks = self.db.file_chunks(file["id"])
        self.bus.emit("download", f"⬇ streaming {file['name']} ({len(chunks)} chunks)", owner=owner_id)
        failovers: list[tuple[str, str, float]] = []
        for c in chunks:
            yield await self.read_chunk(c["hash"], failovers)
        if failovers:
            nodes = sorted({f[0] for f in failovers})
            self.bus.emit(
                "failover",
                f"↪ {len(failovers)}/{len(chunks)} chunks of {file['name']} served by replicas ({', '.join(nodes)})",
                owner=owner_id,
                count=len(failovers),
                hops=[{"node": n, "hash": h, "pos": p} for n, h, p in failovers[:16]],
            )

    async def delete_file(self, file: dict, owner_id: int) -> None:
        self.db.delete_file(file["id"])
        self.bus.emit("file_deleted", f"🗑 {file['name']} deleted", owner=owner_id)
        self.bus.emit("state")


def _pos(chunk_id: str) -> float:
    return chunk_position(chunk_id) / RING_SIZE
