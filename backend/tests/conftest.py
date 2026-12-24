"""Test harness: a whole Hivestore cluster in one process.

The coordinator's HTTP client is wired to a `MultiASGITransport` that routes
`http://nodeX/...` straight into each node's ASGI app. Real code paths, real failures
(nodes can be crashed, corrupted or partitioned), no sockets, fully deterministic.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

import httpx
import pytest

from hivestore.coordinator.app import create_app
from hivestore.coordinator.coldstore import LocalColdStore
from hivestore.coordinator.config import Settings
from hivestore.node.app import create_app as create_node_app

TOKEN = "test-cluster-token"
CHUNK = 64 * 1024  # small chunks so modest test files span many chunks


class FakeClock:
    def __init__(self, start: float = 1_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class MultiASGITransport(httpx.AsyncBaseTransport):
    def __init__(self, apps: dict[str, object]) -> None:
        self.transports = {host: httpx.ASGITransport(app=app) for host, app in apps.items()}
        self.hooks: list = []  # async callables(request) run before each request, for fault injection

    def add_app(self, host: str, app: object) -> None:
        self.transports[host] = httpx.ASGITransport(app=app)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        for hook in self.hooks:
            await hook(request)
        transport = self.transports.get(request.url.host)
        if transport is None:
            raise httpx.ConnectError(f"no route to host {request.url.host}")
        return await transport.handle_async_request(request)


@dataclass
class Env:
    client: httpx.AsyncClient
    app: object
    svc: object
    clock: FakeClock
    transport: MultiASGITransport
    tmp_path: object
    headers: dict = field(default_factory=dict)
    nodes: list = field(default_factory=list)

    async def register(self, username="alice", password="secret-pass") -> dict:
        r = await self.client.post("/api/auth/register", json={"username": username, "password": password})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['token']}"}

    async def upload(self, data: bytes, name="file.bin", n=None, w=None, headers=None):
        params = {"name": name}
        if n:
            params["n"] = n
        if w:
            params["w"] = w
        return await self.client.put("/api/files", params=params, content=data, headers=headers or self.headers)

    async def download(self, file_id: int, headers=None):
        return await self.client.get(f"/api/files/{file_id}/download", headers=headers or self.headers)

    async def chaos(self, action: str, node: str | None = None, headers=None):
        path = f"/api/chaos/nodes/{node}/{action}" if node else f"/api/chaos/{action}"
        return await self.client.post(path, headers=headers or self.headers)

    async def beat(self, times: int = 2) -> None:
        for _ in range(times):
            await self.svc.cluster.heartbeat_once()

    def holders(self, chunk_hash: str) -> list[str]:
        return sorted(self.svc.db.replicas_of(chunk_hash))


async def make_env(tmp_path, node_ids=("node1", "node2", "node3"), standby=(), **overrides) -> Env:
    clock = FakeClock()
    node_apps = {nid: create_node_app(nid, tmp_path / "nodes" / nid, TOKEN) for nid in (*node_ids, *standby)}
    transport = MultiASGITransport({nid: app for nid, app in node_apps.items() if nid in node_ids})
    http = httpx.AsyncClient(transport=transport)
    settings = Settings(
        node_urls={nid: f"http://{nid}" for nid in node_ids},
        standby_urls={nid: f"http://{nid}" for nid in standby},
        cluster_token=TOKEN,
        jwt_secret="test-secret-test-secret-test-secret-0123",
        db_path=str(tmp_path / "hivestore.db"),
        chunk_size=CHUNK,
        down_after=1,
        repair_grace=10.0,
        gc_grace=0.0,
        orphan_grace=0.0,
        cold_after=3600.0,
        vnodes=64,
        background_tasks=False,
    )
    for k, v in overrides.items():
        setattr(settings, k, v)
    app = create_app(settings, http_client=http, cold_store=LocalColdStore(tmp_path / "cold"), clock=clock)
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://coordinator")
    env = Env(client, app, app.state.svc, clock, transport, tmp_path, nodes=list(node_ids))
    env.node_apps = node_apps  # type: ignore[attr-defined]
    env.headers = await env.register("admin", "admin-pass")  # first user = admin
    return env


@pytest.fixture
async def env(tmp_path):
    e = await make_env(tmp_path)
    yield e
    await e.client.aclose()


@pytest.fixture
async def env4(tmp_path):
    """Four nodes up and a fifth (node5) on standby, for repair and scale-out tests."""
    e = await make_env(tmp_path, node_ids=("node1", "node2", "node3", "node4"), standby=("node5",))
    yield e
    await e.client.aclose()


def blob(size: int, seed: int = 1) -> bytes:
    return os.urandom(size) if seed == 0 else bytes((i * seed + (i >> 8)) % 251 for i in range(size))
