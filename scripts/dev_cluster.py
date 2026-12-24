"""Start a full local cluster (4 node processes + coordinator) without Docker.

    python scripts/dev_cluster.py            # coordinator on :8000, nodes on :9001-9004 (node4 is standby)

Data lives in ./.devdata. Ctrl+C stops everything. Works the same on Windows, macOS and Linux.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / ".devdata"
TOKEN = "dev-cluster-token"


def main() -> None:
    if "--fresh" in sys.argv and DATA.exists():
        shutil.rmtree(DATA)
    DATA.mkdir(exist_ok=True)
    env_base = {**os.environ, "PYTHONPATH": str(ROOT / "backend"), "CLUSTER_TOKEN": TOKEN}
    procs: list[subprocess.Popen] = []

    def spawn(module: str, port: int, extra: dict[str, str]) -> None:
        env = {**env_base, **extra}
        procs.append(
            subprocess.Popen(
                [sys.executable, "-m", "uvicorn", module, "--factory", "--port", str(port), "--log-level", "warning"],
                env=env,
                cwd=ROOT,
            )
        )

    for i in range(1, 5):
        spawn("hivestore.node.app:create_app", 9000 + i, {"NODE_ID": f"node{i}", "DATA_DIR": str(DATA / f"node{i}")})
    spawn(
        "hivestore.coordinator.app:create_app",
        8000,
        {
            "NODES": ",".join(f"node{i}=http://127.0.0.1:900{i}" for i in (1, 2, 3)),
            "STANDBY_NODES": "node4=http://127.0.0.1:9004",
            "DB_PATH": str(DATA / "hivestore.db"),
            "COLD_DIR": str(DATA / "cold"),
            "CHUNK_SIZE": os.environ.get("CHUNK_SIZE", "262144"),
            "COLD_AFTER": os.environ.get("COLD_AFTER", "120"),
            "TIER_INTERVAL": "10",
            "REPAIR_GRACE": "8",
            "SCRUB_INTERVAL": "30",
            "CORS_ORIGINS": "http://localhost:5173",
        },
    )
    print("Hivestore dev cluster up: API http://localhost:8000/docs  |  dashboard: cd dashboard && npm run dev")
    try:
        signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
        while all(p.poll() is None for p in procs):
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()


if __name__ == "__main__":
    main()
