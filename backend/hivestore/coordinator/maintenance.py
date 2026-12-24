"""Background janitors: self-healing re-replication, scrubbing, garbage collection, cold tiering."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from typing import Any

from hivestore.coordinator.cluster import Cluster, NodeUnavailable
from hivestore.coordinator.coldstore import ColdStore
from hivestore.coordinator.config import Settings
from hivestore.coordinator.db import Database
from hivestore.coordinator.events import EventBus
from hivestore.coordinator.storage import StorageService, _pos

log = logging.getLogger("hivestore.maintenance")


class Maintenance:
    def __init__(
        self,
        cluster: Cluster,
        storage: StorageService,
        db: Database,
        bus: EventBus,
        cold: ColdStore,
        settings: Settings,
        clock: Callable[[], float],
    ) -> None:
        self.cluster, self.storage, self.db, self.bus = cluster, storage, db, bus
        self.cold, self.settings, self.clock = cold, settings, clock
        self._repair_lock = asyncio.Lock()
        storage.maintenance = self

    # ---- self-healing & rebalancing ---------------------------------------------------
    async def repair_once(self) -> dict[str, int]:
        """Make every chunk live on its N ring-assigned nodes.

        * fewer than N live copies           -> "repair"    (a node died / data lost)
        * N live copies but on the wrong nodes -> "rebalance" (ring changed, e.g. node joined)
        Copies are verified by checksum before and implicitly after (the node re-hashes on PUT).
        """
        async with self._repair_lock:
            stats = {"repaired": 0, "rebalanced": 0, "dropped": 0, "unrecoverable": 0}
            reach = self.cluster.reachable_ids()
            placement = self.cluster.placement_members()
            replicas = self.db.all_replicas()
            for chunk in self.db.hot_chunks():
                cid, n = chunk["hash"], chunk["n"]
                holders = [r for r in replicas.get(cid, []) if r in reach]
                if not holders:
                    if replicas.get(cid):
                        stats["unrecoverable"] += 1  # copies exist but every holder is unreachable right now
                    continue
                desired = self.cluster.ring.lookup(cid, n, allowed=placement)
                missing = [d for d in desired if d in reach and d not in holders]
                if missing:
                    data = await self.storage.fetch_verified(cid, holders)
                    if data is None:
                        continue
                    kind = "repair" if len(holders) < n else "rebalance"
                    for dst in missing:
                        try:
                            await self.cluster.put_chunk(dst, cid, data)
                        except NodeUnavailable:
                            continue
                        self.db.add_replica(cid, dst)
                        src = holders[0]
                        holders.append(dst)
                        stats["repaired" if kind == "repair" else "rebalanced"] += 1
                        self.bus.emit(
                            "repair_copy",
                            f"{'🩹 re-replicated' if kind == 'repair' else '⚖ rebalanced'} {cid[:8]}  {src} → {dst}",
                            kind=kind,
                            src=src,
                            dst=dst,
                            hash=cid[:8],
                            pos=_pos(cid),
                        )
                if len([d for d in desired if d in holders]) >= n:
                    for extra in [h for h in holders if h not in desired]:
                        await self.cluster.delete_chunk(extra, cid)
                        self.db.remove_replica(cid, extra)
                        stats["dropped"] += 1
            if stats["repaired"] or stats["rebalanced"] or stats["dropped"]:
                self.bus.emit("state")
            return stats

    # ---- scrubbing --------------------------------------------------------------------
    async def scrub_once(self) -> dict[str, int]:
        stats = {"corrupt": 0, "missing": 0, "orphans": 0}
        now_grace = self.settings.orphan_grace
        for node_id in sorted(self.cluster.reachable_ids()):
            try:
                resp = await self.cluster.call(node_id, "POST", "/scrub")
                report: dict[str, Any] = resp.json()
            except (NodeUnavailable, ValueError):
                continue
            present = {h: age for h, age in report["present"]}
            corrupt = set(report["corrupt"])
            for cid in corrupt:
                stats["corrupt"] += 1
                await self.storage.report_bad_replica(node_id, cid, "scrub found bit-rot")
            for cid in set(self.db.replicas_on(node_id)) - set(present):
                stats["missing"] += 1
                self.db.remove_replica(cid, node_id)
                self.bus.emit("replica_missing", f"{node_id} no longer has {cid[:8]}", node=node_id, hash=cid[:8])
            for cid, age in present.items():
                if cid in corrupt:
                    continue
                row = self.db.get_chunk(cid)
                orphan = row is None or row["refcount"] <= 0 or row["tier"] == "cold"
                if orphan and age >= now_grace:
                    stats["orphans"] += 1
                    await self.cluster.delete_chunk(node_id, cid)
        self.bus.emit(
            "scrub_done",
            f"🔎 scrub: {stats['corrupt']} corrupt, {stats['missing']} missing, {stats['orphans']} orphans",
            **stats,
        )
        await self.repair_once()
        self.bus.emit("state")
        return stats

    # ---- garbage collection -----------------------------------------------------------
    async def gc_once(self) -> int:
        dead = self.db.pop_dead_chunks(self.clock() - self.settings.gc_grace)
        for row in dead:
            for node_id in row["replicas"]:
                if node_id in self.cluster.nodes:
                    await self.cluster.delete_chunk(node_id, row["hash"])
            if row["tier"] == "cold":
                await self.cold.delete(row["hash"])
        if dead:
            self.bus.emit("gc", f"🧹 garbage-collected {len(dead)} unreferenced chunk(s)")
            self.bus.emit("state")
        return len(dead)

    # ---- cold tiering -----------------------------------------------------------------
    async def demote_once(self, file_id: int | None = None, force: bool = False) -> int:
        cutoff = self.clock() - self.settings.cold_after
        moved = 0
        for chunk in self.db.hot_chunks(file_id):
            if not force and chunk["last_access"] > cutoff:
                continue
            cid = chunk["hash"]
            holders = self.db.replicas_of(cid)
            data = await self.storage.fetch_verified(cid, holders)
            if data is None:
                continue
            await self.cold.put(cid, data)
            self.db.set_tier(cid, "cold")
            self.db.clear_replicas(cid)
            for node_id in holders:
                if node_id in self.cluster.nodes:
                    await self.cluster.delete_chunk(node_id, cid)
            moved += 1
            self.bus.emit(
                "tier_demote", f"☁ {cid[:8]} moved to cold tier ({self.cold.name})", hash=cid[:8], pos=_pos(cid)
            )
        if moved:
            self.bus.emit("state")
        return moved

    async def promote(self, chunk: dict[str, Any], data: bytes) -> None:
        cid = chunk["hash"]
        targets = self.cluster.ring.lookup(cid, chunk["n"], allowed=self.cluster.reachable_ids())
        placed = []
        for node_id in targets:
            try:
                await self.cluster.put_chunk(node_id, cid, data)
            except NodeUnavailable:
                continue
            placed.append(node_id)
        if not placed:
            return  # keep it cold; the read still succeeded from the object store
        for node_id in placed:
            self.db.add_replica(cid, node_id)
        self.db.set_tier(cid, "hot")
        self.bus.emit(
            "tier_promote", f"🔥 {cid[:8]} promoted back to hot tier", hash=cid[:8], pos=_pos(cid), replicas=placed
        )
        self.bus.emit("state")

    # ---- background loops -------------------------------------------------------------
    def start(self) -> list[asyncio.Task]:
        s = self.settings
        loops = [
            (self.cluster.heartbeat_once, s.heartbeat_interval),
            (self.repair_once, s.repair_interval),
            (self.scrub_once, s.scrub_interval),
            (self._tier_and_gc, s.tier_interval),
        ]
        return [asyncio.create_task(self._forever(fn, every), name=fn.__name__) for fn, every in loops]

    async def _tier_and_gc(self) -> None:
        await self.demote_once()
        await self.gc_once()

    @staticmethod
    async def _forever(fn: Callable, every: float) -> None:
        while True:
            try:
                await fn()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("background task %s failed", getattr(fn, "__name__", fn))
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.sleep(every)
