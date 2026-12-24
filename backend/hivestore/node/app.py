"""Storage node: a tiny HTTP service that stores, serves and verifies chunks.

Run:  NODE_ID=node1 DATA_DIR=/data uvicorn hivestore.node.app:create_app --factory --port 9001
"""

from __future__ import annotations

import hmac
import os
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from hivestore.common import TOKEN_HEADER, is_valid_hash
from hivestore.node.store import ChunkStore


def create_app(
    node_id: str | None = None,
    data_dir: str | Path | None = None,
    token: str | None = None,
) -> FastAPI:
    node_id = node_id or os.environ.get("NODE_ID", "node")
    data_dir = Path(data_dir or os.environ.get("DATA_DIR", "./data"))
    token = token if token is not None else os.environ.get("CLUSTER_TOKEN", "dev-cluster-token")

    store = ChunkStore(data_dir)
    state = {"failed": False}
    started = time.time()
    app = FastAPI(title=f"Hivestore storage node {node_id}")

    @app.middleware("http")
    async def gate(request: Request, call_next):
        path = request.url.path
        if path != "/health":
            supplied = request.headers.get(TOKEN_HEADER, "")
            if not hmac.compare_digest(supplied, token):
                return JSONResponse({"detail": "bad cluster token"}, status_code=401)
        if state["failed"] and not path.startswith("/admin"):
            return JSONResponse({"detail": "node failure (simulated)"}, status_code=503)
        return await call_next(request)

    @app.get("/health")
    async def health():
        count, total = await run_in_threadpool(store.usage)
        return {
            "status": "ok",
            "node_id": node_id,
            "chunks": count,
            "bytes": total,
            "uptime": round(time.time() - started, 1),
        }

    @app.put("/chunks/{chunk_id}")
    async def put_chunk(chunk_id: str, request: Request):
        if not is_valid_hash(chunk_id):
            raise HTTPException(400, "invalid chunk id")
        data = await request.body()
        try:
            await run_in_threadpool(store.put, chunk_id, data)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"stored": chunk_id, "size": len(data)}

    @app.get("/chunks/{chunk_id}")
    async def get_chunk(chunk_id: str):
        if not is_valid_hash(chunk_id):
            raise HTTPException(400, "invalid chunk id")
        data = await run_in_threadpool(store.get, chunk_id)
        if data is None:
            raise HTTPException(404, "chunk not found")
        return Response(content=data, media_type="application/octet-stream")

    @app.delete("/chunks/{chunk_id}")
    async def delete_chunk(chunk_id: str):
        if not is_valid_hash(chunk_id):
            raise HTTPException(400, "invalid chunk id")
        return {"deleted": await run_in_threadpool(store.delete, chunk_id)}

    @app.post("/scrub")
    async def scrub():
        present, corrupt = await run_in_threadpool(store.scrub)
        return {"present": present, "corrupt": corrupt}

    # --- chaos / admin endpoints (still protected by the cluster token) -----------------
    @app.post("/admin/fail")
    async def admin_fail():
        state["failed"] = True
        return {"failed": True}

    @app.post("/admin/revive")
    async def admin_revive():
        state["failed"] = False
        return {"failed": False}

    @app.post("/admin/corrupt")
    async def admin_corrupt(chunk_id: str | None = None):
        target = chunk_id or await run_in_threadpool(store.any_chunk)
        if not target or not await run_in_threadpool(store.corrupt, target):
            raise HTTPException(404, "nothing to corrupt")
        return {"corrupted": target}

    return app
