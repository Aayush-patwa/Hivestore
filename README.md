# Hivestore FS

A small distributed file store in the spirit of GFS/HDFS, with a live dashboard that shows the cluster working.
Files are split into content-addressed chunks, placed on a **consistent-hash ring**, replicated with a **tunable write quorum**,
**self-heal** when nodes die, and cold chunks tier out to an **S3-compatible object store**.

Evolved from a college Distributed Computing project (sockets + SQLite + Tkinter) into a FastAPI + React + Docker system with tests and CI/CD.

```
 Browser (React) ──HTTP/WS──► nginx ──► Coordinator (FastAPI + SQLite metadata)
                                            │  consistent-hash ring · quorum writes · repair · scrub · tiering
                         ┌──────────────────┼──────────────────┐            ┌────────────────┐
                      node1              node2              node3 ...      │ MinIO / S3     │ ◄─ cold tier
                  (chunk store)      (chunk store)      (chunk store)      └────────────────┘
```

## Features
| Area | What it does |
|---|---|
| Chunking | Streaming upload, 1 MiB chunks (configurable), SHA-256 content addressing, no whole-file buffering |
| Placement | Consistent hashing with 64 virtual nodes per node. Adding a node moves only ~1/N of the data |
| Replication | Per-file **N** replicas and write quorum **W**. Upload succeeds only after W acks, and nothing is committed otherwise |
| Self-healing | Heartbeats + grace period, then automatic re-replication; rebalancing when a node joins |
| Integrity | Checksum verified on every read; background scrub finds bit-rot, wiped disks and orphaned chunks |
| Dedup | Identical chunks are stored once (refcounted, garbage-collected) |
| Cold tier | Idle chunks move to S3/MinIO and are promoted back on read |
| Auth | scrypt-salted passwords, JWT, short-lived signed download links, per-user file isolation, admin-only chaos |
| Dashboard | The live hash ring, chunk constellation, chaos lab (crash, bit-rot, partition, add node), event stream |

## Run it
**Docker (full stack, includes MinIO):**
```bash
docker compose up --build        # dashboard http://localhost:8080  ·  API docs http://localhost:8000/docs
```
**No Docker (Windows/macOS/Linux):**
```bash
pip install -r requirements.txt
python scripts/dev_cluster.py    # coordinator :8000 + nodes :9001-9004   (terminal 1)
cd dashboard && npm install && npm run dev      # http://localhost:5173   (terminal 2)
```
The **first account you register becomes admin** and unlocks the Chaos Lab.

## 5-minute demo script
1. Register, upload a few MB file with N=3, W=2. Watch chunks fly to their nodes. Click the file to light its constellation.
2. Upload the *same file again* and watch the toast report every chunk deduplicated.
3. **Crash** a node, then download the file: it is byte-identical (event stream shows the failover). After the grace period the amber chunks turn white as repair re-replicates.
4. **Add node4**: the ring re-colours and only ~1/N of the chunks move (`rebalance` events).
5. **Bit-rot** a node, then **Run scrub**: the corrupt chunk is detected, discarded and re-created from a good replica.
6. **Isolate** two nodes (partition) and upload with W=2: rejected, nothing committed. Retry with W=1: accepted but degraded, and repaired after **Heal**.
7. Click the cloud icon on a file to demote it to the cold tier, then download it: it is promoted back.

## Tests and quality
```bash
pip install -r requirements-dev.txt
pytest --cov=hivestore              # 35 backend tests incl. fault injection, ~87% coverage
ruff check backend && mypy backend/hivestore
cd dashboard && npm test         # 18 tests, rendered against real backend snapshots
python scripts/smoke.py http://localhost:8000    # end-to-end against a running cluster
python scripts/bench.py http://localhost:8000    # throughput + p50/p95/p99 (use your own numbers)
```
Fault-injection tests cover: node crash mid-upload, 2-of-3 nodes down, all replicas down (explicit 503, never wrong bytes),
partition vs. quorum, bit-rot, wiped disk, orphaned chunks, scale-out movement bounds, cold-tier round trips.

## CI/CD (`.github/workflows/pipeline.yml`)
`backend` (ruff, mypy, pytest, 80% coverage gate) + `dashboard` (tests, build) -> `e2e` (compose up, smoke test that kills a node) and `scan` (Trivy)
-> `publish` (images to GHCR) -> `deploy` (SSH to a VM, health-check, **automatic rollback**, post-deploy smoke test).

Enable deploy: run `deploy/setup-vm.sh` once on any Linux VM (AWS/Oracle/Azure/DO), then set in GitHub:
secrets `DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_SSH_KEY`; variables `DEPLOY_ENABLED=true`, `DEPLOY_URL=http://<vm-ip-or-domain>`;
create an `production` environment (optionally with required reviewers). Set `SITE_ADDRESS` in the VM's `.env` for automatic HTTPS.

## Design decisions and honest trade-offs (interview notes)
- **CP, not AP.** If fewer than W nodes are reachable, writes are rejected rather than accepted loosely. Reads fail loudly (503) instead of returning unverified data.
- **Why no read quorum (R)?** Chunks are immutable and content-addressed, so any replica whose SHA-256 matches is by definition correct. Checksum verification replaces R. Mutable data would need R+W>N.
- **Sloppy placement.** Writes go to the first N *reachable* nodes on the ring; repair later moves copies to their ideal home.
- **Single coordinator = single point of failure** for metadata (SQLite). Next step would be a replicated metadata log (Raft) or Postgres with a standby.
- **Partition is simulated** from the coordinator's point of view (nodes stay alive but unreachable). It demonstrates quorum behaviour, not a real network split.
- **Cross-user dedup** can leak "does this chunk already exist" via timing; per-user dedup would be the privacy-preserving variant.
- **Orphans from failed uploads** are reclaimed by the scrubber after a grace period instead of requiring distributed transactions.

## Layout
`backend/hivestore/{coordinator,node}` services · `backend/tests` · `dashboard/` React + Vite · `docker/` · `deploy/` · `scripts/` · `loadtest/` · `.github/`

## Resume bullets (fill the brackets with YOUR measured numbers)
- Built a fault-tolerant distributed file store (Python/FastAPI, React, Docker) with SHA-256 chunking, consistent-hash placement and tunable N/W quorum replication across [N] containerized nodes.
- Implemented self-healing re-replication, checksum scrubbing and S3/MinIO cold-tier migration; verified zero data loss under [X] injected failure scenarios in CI.
- Shipped a CI/CD pipeline (GitHub Actions: lint, type-check, [N] tests at [X]% coverage, container e2e, Trivy scan, GHCR publish, SSH deploy with automatic rollback) to [cloud provider].
- Benchmarked [X] MB/s upload / [Y] MB/s download, p95 [Z] ms; adding a node relocated [W]% of chunks.
