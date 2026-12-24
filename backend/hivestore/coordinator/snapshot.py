"""Builds the JSON snapshot the dashboard renders (nodes, ring, chunk constellation, stats)."""

from __future__ import annotations

from typing import Any

from hivestore.coordinator.cluster import Cluster
from hivestore.coordinator.config import Settings
from hivestore.coordinator.db import Database
from hivestore.coordinator.ring import RING_SIZE, chunk_position

MAX_CHUNKS = 2500


def build_snapshot(cluster: Cluster, db: Database, settings: Settings, user: dict[str, Any]) -> dict[str, Any]:
    reach = cluster.reachable_ids()
    replicas = db.all_replicas()
    is_admin = bool(user["is_admin"])

    # which of *this user's* files reference each chunk (admins see everything)
    scope = None if is_admin else user["id"]
    files = db.list_files(scope)
    chunk_files: dict[str, list[int]] = {}
    for f in files:
        for c in db.file_chunks(f["id"]):
            chunk_files.setdefault(c["hash"], []).append(f["id"])

    live_rows = {c["hash"]: c for c in db.live_chunks()}
    ok = under = lost = cold = 0
    copies_live = copies_want = 0
    chunks_out: list[dict[str, Any]] = []
    for cid, row in live_rows.items():
        holders = [r for r in replicas.get(cid, []) if r in reach]
        if row["tier"] == "hot":
            copies_live += min(len(holders), row["n"])
            copies_want += row["n"]
        if row["tier"] == "cold":
            state = "cold"
            cold += 1
        elif not holders:
            state = "lost"
            lost += 1
        elif len(holders) < row["n"]:
            state = "under"
            under += 1
        else:
            state = "ok"
            ok += 1
        if cid in chunk_files and len(chunks_out) < MAX_CHUNKS:
            chunks_out.append(
                {
                    "id": cid[:8],
                    "pos": chunk_position(cid) / RING_SIZE,
                    "size": row["size"],
                    "tier": row["tier"],
                    "n": row["n"],
                    "state": state,
                    "replicas": replicas.get(cid, []) if row["tier"] == "hot" else [],
                    "live": holders,
                    "files": chunk_files[cid],
                }
            )

    totals = db.totals()
    replica_total = max(1, sum(n.chunks for n in cluster.nodes.values()))
    return {
        "me": {"id": user["id"], "username": user["username"], "is_admin": is_admin},
        "nodes": [
            {
                "id": n.id,
                "idx": n.seq,
                "up": n.reachable,
                "isolated": n.isolated,
                "latency_ms": round(n.latency_ms, 1) if n.latency_ms is not None else None,
                "chunks": n.chunks,
                "bytes": n.bytes,
                "share": round(n.chunks / replica_total, 3),
            }
            for n in sorted(cluster.nodes.values(), key=lambda x: x.seq)
        ],
        "standby": [{"id": i, "url": u} for i, u in cluster.pending_standby().items()],
        "ring": {"vnodes": settings.vnodes, "tokens": [[round(p, 5), n] for p, n in cluster.ring.tokens()]},
        "chunks": chunks_out,
        "files": [
            {
                "id": f["id"],
                "name": f["name"],
                "size": f["size"],
                "chunks": f["chunks"],
                "n": f["n"],
                "w": f["w"],
                "created_at": f["created_at"],
                "owner": f["owner"],
            }
            for f in files
        ],
        "stats": {
            "nodes_up": sum(1 for n in cluster.nodes.values() if n.reachable),
            "nodes_total": len(cluster.nodes),
            "chunks_total": totals["unique_chunks"],
            "chunks_cold": cold,
            "chunks_under_replicated": under,
            "chunks_unavailable": lost,
            "durability": round(100 * copies_live / copies_want, 1) if copies_want else 100.0,
            "logical_bytes": totals["logical_bytes"],
            "unique_bytes": totals["unique_bytes"],
            "dedup_ratio": round(totals["logical_bytes"] / totals["unique_bytes"], 2)
            if totals["unique_bytes"]
            else 1.0,
            "files": totals["files"],
        },
        "config": {
            "chunk_size": settings.chunk_size,
            "default_n": settings.default_n,
            "default_w": settings.default_w,
            "max_n": len(cluster.nodes),
            "cold_after": settings.cold_after,
        },
        "partition": [n.id for n in cluster.nodes.values() if n.isolated],
    }
