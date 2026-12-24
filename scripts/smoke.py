"""End-to-end smoke test against a *running* cluster (local, docker-compose in CI, or production).

    python scripts/smoke.py http://localhost:8000

It registers a throw-away user, uploads a multi-chunk file, kills a node, proves the file is still
readable byte-for-byte, then revives the node. Exit code 0 means the cluster is healthy.
"""

from __future__ import annotations

import hashlib
import os
import sys
import time
import uuid

import httpx

BASE = (sys.argv[1] if len(sys.argv) > 1 else os.environ.get("BASE_URL", "http://localhost:8000")).rstrip("/")


def step(msg: str) -> None:
    print(f"  ✓ {msg}", flush=True)


def main() -> int:
    with httpx.Client(base_url=BASE, timeout=30) as c:
        for _ in range(60):  # wait for the cluster to come up
            try:
                if c.get("/health").json().get("nodes_up", 0) >= 3:
                    break
            except Exception:
                pass
            time.sleep(1)
        else:
            print("cluster never became healthy")
            return 1
        step("cluster healthy (>= 3 nodes up)")

        user = f"smoke-{uuid.uuid4().hex[:8]}"
        r = c.post("/api/auth/register", json={"username": user, "password": "smoke-test-pass"})
        r.raise_for_status()
        h = {"Authorization": f"Bearer {r.json()['token']}"}
        is_admin = r.json()["user"]["is_admin"]
        step(f"registered {user} (admin={is_admin})")

        payload = os.urandom(1_300_000)
        up = c.put("/api/files", params={"name": "smoke.bin", "n": 3, "w": 2}, content=payload, headers=h)
        up.raise_for_status()
        meta = up.json()
        assert meta["chunks"] >= 2, meta
        step(f"uploaded {meta['size']:,} bytes as {meta['chunks']} chunks (N=3, W=2)")

        down = c.get(f"/api/files/{meta['id']}/download", headers=h)
        assert hashlib.sha256(down.content).digest() == hashlib.sha256(payload).digest()
        step("download is byte-identical (sha256 match)")

        if is_admin:
            nodes = [n["id"] for n in c.get("/api/state", headers=h).json()["nodes"]]
            victim = nodes[0]
            c.post(f"/api/chaos/nodes/{victim}/fail", headers=h).raise_for_status()
            step(f"killed {victim}")
            down = c.get(f"/api/files/{meta['id']}/download", headers=h)
            assert down.status_code == 200 and hashlib.sha256(down.content).digest() == hashlib.sha256(payload).digest()
            step("file still downloads byte-identical with one node dead (replica failover)")
            c.post(f"/api/chaos/nodes/{victim}/revive", headers=h).raise_for_status()
            step(f"revived {victim}")
        else:
            print("  (not the first user, so admin-only chaos steps were skipped)")

        c.delete(f"/api/files/{meta['id']}", headers=h).raise_for_status()
        step("cleaned up")
    print("SMOKE TEST PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
