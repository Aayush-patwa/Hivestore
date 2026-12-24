"""Coordinator HTTP API (FastAPI): auth, chunked file storage, cluster state, chaos controls, live events."""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from hivestore.coordinator import auth
from hivestore.coordinator.cluster import Cluster, NodeUnavailable
from hivestore.coordinator.coldstore import ColdStore, build_cold_store
from hivestore.coordinator.config import Settings
from hivestore.coordinator.db import Database, UploadConflict
from hivestore.coordinator.events import EventBus
from hivestore.coordinator.maintenance import Maintenance
from hivestore.coordinator.snapshot import build_snapshot
from hivestore.coordinator.storage import QuorumError, StorageService

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")


class Credentials(BaseModel):
    username: str
    password: str = Field(min_length=6, max_length=128)


class PartitionBody(BaseModel):
    isolated: list[str]


class Services:
    """Everything the routes need, wired once and stored on `app.state` (also handy for tests)."""

    def __init__(self, settings: Settings, http: httpx.AsyncClient, cold: ColdStore | None, clock: Callable[[], float]):
        self.settings, self.clock = settings, clock
        self.db = Database(settings.db_path, clock)
        self.bus = EventBus(clock)
        self.http = http
        self.cluster = Cluster(settings, self.db, self.bus, http, clock)
        self.cold = cold or build_cold_store(settings)
        self.storage = StorageService(self.cluster, self.db, self.bus, self.cold, settings, clock)
        self.maintenance = Maintenance(self.cluster, self.storage, self.db, self.bus, self.cold, settings, clock)


def create_app(
    settings: Settings | None = None,
    http_client: httpx.AsyncClient | None = None,
    cold_store: ColdStore | None = None,
    clock: Callable[[], float] = time.time,
) -> FastAPI:
    settings = settings or Settings.from_env()
    if os.environ.get("HIVESTORE_ENV") == "production" and (
        settings.jwt_secret.startswith("dev-") or settings.cluster_token.startswith("dev-")
    ):
        raise RuntimeError(
            "refusing to start in production with the built-in dev secrets; set JWT_SECRET and CLUSTER_TOKEN"
        )
    own_http = http_client is None
    http = http_client or httpx.AsyncClient()
    svc = Services(settings, http, cold_store, clock)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        tasks: list[asyncio.Task] = []
        if settings.background_tasks:
            await svc.cluster.heartbeat_once()
            tasks = svc.maintenance.start()
        yield
        for t in tasks:
            t.cancel()
        for t in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await t
        if own_http:
            await http.aclose()
        svc.db.close()

    app = FastAPI(title="Hivestore FS coordinator", version="1.0.0", lifespan=lifespan)
    app.state.svc = svc
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"], allow_headers=["*"])

    # ---- auth plumbing ----------------------------------------------------------------
    def user_from_claims(claims: dict[str, Any] | None) -> dict[str, Any]:
        user = svc.db.user_by_id(int(claims["sub"])) if claims else None
        if not user:
            raise HTTPException(401, "invalid or expired token")
        return user

    def current_user(request: Request) -> dict[str, Any]:
        header = request.headers.get("authorization", "")
        token = header[7:] if header.lower().startswith("bearer ") else ""
        return user_from_claims(auth.decode_token(settings.jwt_secret, token))

    def admin_user(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        if not user["is_admin"]:
            raise HTTPException(403, "admin only")
        return user

    def token_response(user: dict[str, Any]) -> dict[str, Any]:
        token = auth.issue_token(settings.jwt_secret, settings.jwt_ttl, user)
        return {
            "token": token,
            "user": {"id": user["id"], "username": user["username"], "is_admin": bool(user["is_admin"])},
        }

    def own_file(file_id: int, user: dict[str, Any]) -> dict[str, Any]:
        f = svc.db.get_file(file_id, None if user["is_admin"] else user["id"])
        if not f:
            raise HTTPException(404, "file not found")
        return f

    # ---- health -----------------------------------------------------------------------
    @app.get("/health")
    async def health():
        up = len(svc.cluster.reachable_ids())
        return {"status": "ok" if up else "degraded", "nodes_up": up, "nodes_total": len(svc.cluster.nodes)}

    # ---- auth -------------------------------------------------------------------------
    @app.post("/api/auth/register")
    async def register(body: Credentials):
        if not USERNAME_RE.match(body.username):
            raise HTTPException(422, "username must be 3-32 chars: letters, digits, _ . -")
        try:
            uid = svc.db.create_user(body.username, auth.hash_password(body.password), svc.db.user_count() == 0)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return token_response(svc.db.user_by_id(uid))  # type: ignore[arg-type]

    @app.post("/api/auth/login")
    async def login(body: Credentials):
        user = svc.db.user_by_name(body.username)
        if not user or not auth.verify_password(body.password, user["pw_hash"]):
            raise HTTPException(401, "wrong username or password")
        return token_response(user)

    @app.get("/api/me")
    async def me(user: dict[str, Any] = Depends(current_user)):
        return {"id": user["id"], "username": user["username"], "is_admin": bool(user["is_admin"])}

    # ---- files ------------------------------------------------------------------------
    @app.get("/api/files")
    async def list_files(user: dict[str, Any] = Depends(current_user)):
        return svc.db.list_files(None if user["is_admin"] else user["id"])

    @app.get("/api/files/{file_id}")
    async def file_detail(file_id: int, user: dict[str, Any] = Depends(current_user)):
        f = own_file(file_id, user)
        chunks = svc.db.file_chunks(file_id)
        for c in chunks:
            c["replicas"] = svc.db.replicas_of(c["hash"])
        return {**f, "chunk_list": chunks}

    @app.put("/api/files", status_code=201)
    async def upload(
        request: Request,
        name: str = Query(min_length=1, max_length=255),
        n: int | None = Query(default=None),
        w: int | None = Query(default=None),
        user: dict[str, Any] = Depends(current_user),
    ):
        n_eff = n or min(settings.default_n, len(svc.cluster.nodes))
        w_eff = w or min(settings.default_w, n_eff)
        try:
            return await svc.storage.upload(user["id"], name, n_eff, w_eff, request.stream())
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except QuorumError as exc:
            return JSONResponse({"detail": str(exc), "code": "quorum_not_met"}, status_code=503)
        except UploadConflict as exc:
            raise HTTPException(409, "a deduplicated chunk was garbage-collected mid-upload; retry") from exc

    @app.post("/api/files/{file_id}/link")
    async def download_link(file_id: int, user: dict[str, Any] = Depends(current_user)):
        f = own_file(file_id, user)
        token = auth.issue_token(settings.jwt_secret, 120, user, purpose="download", fid=f["id"])
        return {"url": f"/api/files/{f['id']}/download?t={token}"}

    @app.get("/api/files/{file_id}/download")
    async def download(request: Request, file_id: int, t: str | None = None):
        if t:
            claims = auth.decode_token(settings.jwt_secret, t, purpose="download")
            if not claims or claims.get("fid") != file_id:
                raise HTTPException(401, "download link expired or invalid")
            user = user_from_claims(claims)
        else:
            user = current_user(request)
        f = own_file(file_id, user)
        readable, total = svc.storage.availability(file_id)
        if readable < total:
            return JSONResponse(
                {
                    "detail": f"{total - readable} of {total} chunks unavailable (all replicas unreachable)",
                    "code": "unavailable",
                },
                status_code=503,
            )
        safe_name = re.sub(r"[^\w.\- ]", "_", f["name"])
        return StreamingResponse(
            svc.storage.download_stream(f, user["id"]),
            media_type="application/octet-stream",
            headers={"Content-Disposition": f'attachment; filename="{safe_name}"', "Content-Length": str(f["size"])},
        )

    @app.delete("/api/files/{file_id}")
    async def delete_file(file_id: int, user: dict[str, Any] = Depends(current_user)):
        await svc.storage.delete_file(own_file(file_id, user), user["id"])
        return {"deleted": file_id}

    @app.post("/api/files/{file_id}/cold")
    async def send_to_cold(file_id: int, user: dict[str, Any] = Depends(current_user)):
        own_file(file_id, user)
        return {"demoted": await svc.maintenance.demote_once(file_id, force=True)}

    # ---- cluster ----------------------------------------------------------------------
    @app.get("/api/state")
    async def state(user: dict[str, Any] = Depends(current_user)):
        return build_snapshot(svc.cluster, svc.db, settings, user)

    @app.post("/api/cluster/nodes/{node_id}/join")
    async def join(node_id: str, _: dict[str, Any] = Depends(admin_user)):
        url = svc.cluster.pending_standby().get(node_id)
        if not url:
            raise HTTPException(404, "no such standby node")
        svc.cluster.join(node_id, url)
        await svc.cluster.heartbeat_once()
        asyncio.create_task(svc.maintenance.repair_once())  # rebalance in the background
        return {"joined": node_id}

    # ---- chaos lab (admin) ------------------------------------------------------------
    def need_node(node_id: str) -> None:
        if node_id not in svc.cluster.nodes:
            raise HTTPException(404, "unknown node")

    @app.post("/api/chaos/nodes/{node_id}/fail")
    async def chaos_fail(node_id: str, _: dict[str, Any] = Depends(admin_user)):
        need_node(node_id)
        await svc.cluster.fail_node(node_id)
        await svc.cluster.heartbeat_once()
        return {"ok": True}

    @app.post("/api/chaos/nodes/{node_id}/revive")
    async def chaos_revive(node_id: str, _: dict[str, Any] = Depends(admin_user)):
        need_node(node_id)
        await svc.cluster.revive_node(node_id)
        return {"ok": True}

    @app.post("/api/chaos/nodes/{node_id}/corrupt")
    async def chaos_corrupt(node_id: str, _: dict[str, Any] = Depends(admin_user)):
        need_node(node_id)
        try:
            chunk = await svc.cluster.corrupt_chunk(node_id)
        except NodeUnavailable as exc:
            raise HTTPException(503, f"{node_id} unreachable") from exc
        if not chunk:
            raise HTTPException(404, "that node holds no chunks")
        return {"corrupted": chunk[:8]}

    @app.post("/api/chaos/partition")
    async def chaos_partition(body: PartitionBody, _: dict[str, Any] = Depends(admin_user)):
        unknown = set(body.isolated) - set(svc.cluster.nodes)
        if unknown:
            raise HTTPException(404, f"unknown node(s): {sorted(unknown)}")
        svc.cluster.set_isolated(set(body.isolated))
        return {"isolated": sorted(body.isolated)}

    @app.post("/api/chaos/heal")
    async def chaos_heal(_: dict[str, Any] = Depends(admin_user)):
        svc.cluster.set_isolated(set())
        return {"isolated": []}

    @app.post("/api/maintenance/scrub")
    async def run_scrub(_: dict[str, Any] = Depends(admin_user)):
        return await svc.maintenance.scrub_once()

    @app.post("/api/maintenance/repair")
    async def run_repair(_: dict[str, Any] = Depends(admin_user)):
        return await svc.maintenance.repair_once()

    @app.post("/api/maintenance/tier")
    async def run_tier(_: dict[str, Any] = Depends(admin_user)):
        return {"demoted": await svc.maintenance.demote_once()}

    # ---- live events ------------------------------------------------------------------
    @app.websocket("/ws")
    async def ws_events(ws: WebSocket, token: str = ""):
        claims = auth.decode_token(settings.jwt_secret, token)
        user = svc.db.user_by_id(int(claims["sub"])) if claims else None
        if not user:
            await ws.close(code=4401)
            return
        await ws.accept()
        queue = svc.bus.subscribe()

        def visible(ev: dict[str, Any]) -> bool:
            return ev["type"] != "heartbeat" and (ev["owner"] is None or user["is_admin"] or ev["owner"] == user["id"])

        try:
            for ev in svc.bus.recent(40):
                if visible(ev):
                    await ws.send_json(ev)
            while True:
                ev = await queue.get()
                if visible(ev):
                    await ws.send_json(ev)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            svc.bus.unsubscribe(queue)

    return app
