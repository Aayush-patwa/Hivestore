"""Tiny load generator: measures upload/download throughput and latency percentiles.

    python scripts/bench.py http://localhost:8000 --files 30 --size-kb 512 --concurrency 4

Prints MB/s and p50/p95/p99 per operation. Use YOUR numbers on your resume, from your machine.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import statistics
import time
import uuid

import httpx


def pct(values: list[float], p: float) -> float:
    s = sorted(values)
    return s[min(len(s) - 1, int(len(s) * p))]


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("base", nargs="?", default="http://localhost:8000")
    ap.add_argument("--files", type=int, default=30)
    ap.add_argument("--size-kb", type=int, default=512)
    ap.add_argument("--concurrency", type=int, default=4)
    args = ap.parse_args()

    async with httpx.AsyncClient(base_url=args.base, timeout=120) as c:
        r = await c.post(
            "/api/auth/register", json={"username": f"bench-{uuid.uuid4().hex[:8]}", "password": "bench-pass-1"}
        )
        h = {"Authorization": f"Bearer {r.json()['token']}"}
        sem = asyncio.Semaphore(args.concurrency)
        payloads = [os.urandom(args.size_kb * 1024) for _ in range(args.files)]
        up_lat: list[float] = []
        dn_lat: list[float] = []
        ids: list[int] = []

        async def up(i: int) -> None:
            async with sem:
                t = time.perf_counter()
                resp = await c.put("/api/files", params={"name": f"b{i}"}, content=payloads[i], headers=h)
                resp.raise_for_status()
                up_lat.append((time.perf_counter() - t) * 1000)
                ids.append(resp.json()["id"])

        async def dn(fid: int) -> None:
            async with sem:
                t = time.perf_counter()
                resp = await c.get(f"/api/files/{fid}/download", headers=h)
                resp.raise_for_status()
                dn_lat.append((time.perf_counter() - t) * 1000)

        t0 = time.perf_counter()
        await asyncio.gather(*(up(i) for i in range(args.files)))
        up_time = time.perf_counter() - t0
        t0 = time.perf_counter()
        await asyncio.gather(*(dn(f) for f in ids))
        dn_time = time.perf_counter() - t0
        for f in ids:
            await c.delete(f"/api/files/{f}", headers=h)

    mb = args.files * args.size_kb / 1024
    print(f"files={args.files} size={args.size_kb}KB concurrency={args.concurrency}")
    for name, lat, secs in (("upload", up_lat, up_time), ("download", dn_lat, dn_time)):
        print(
            f"{name:9s} {mb / secs:6.1f} MB/s  {args.files / secs:6.1f} files/s  "
            f"p50={statistics.median(lat):6.0f}ms p95={pct(lat, 0.95):6.0f}ms p99={pct(lat, 0.99):6.0f}ms"
        )


if __name__ == "__main__":
    asyncio.run(main())
