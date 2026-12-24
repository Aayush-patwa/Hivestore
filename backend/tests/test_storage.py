import hashlib

from conftest import CHUNK, blob


async def test_multi_chunk_roundtrip_with_replication(env):
    data = blob(CHUNK * 5 + 1234)
    r = await env.upload(data, "report.bin", n=3, w=2)
    assert r.status_code == 201, r.text
    meta = r.json()
    assert meta["chunks"] == 6 and meta["size"] == len(data) and meta["deduped_chunks"] == 0

    dl = await env.download(meta["id"])
    assert dl.status_code == 200
    assert hashlib.sha256(dl.content).digest() == hashlib.sha256(data).digest()

    detail = (await env.client.get(f"/api/files/{meta['id']}", headers=env.headers)).json()
    assert len(detail["chunk_list"]) == 6
    assert all(len(c["replicas"]) == 3 for c in detail["chunk_list"])  # N=3 on a 3-node cluster


async def test_empty_and_tiny_files(env):
    for payload in (b"", b"x"):
        meta = (await env.upload(payload, "t")).json()
        assert (await env.download(meta["id"])).content == payload


async def test_chunks_are_content_addressed_and_deduplicated(env):
    data = blob(CHUNK * 4)
    first = (await env.upload(data, "a.bin")).json()
    second = (await env.upload(data, "copy-of-a.bin")).json()
    assert first["deduped_chunks"] == 0 and first["new_bytes"] == len(data)
    assert second["deduped_chunks"] == 4 and second["new_bytes"] == 0
    stats = (await env.client.get("/api/state", headers=env.headers)).json()["stats"]
    assert stats["dedup_ratio"] == 2.0 and stats["chunks_total"] == 4


async def test_delete_is_refcounted_and_garbage_collected(env):
    data = blob(CHUNK * 2)
    a = (await env.upload(data, "a")).json()["id"]
    b = (await env.upload(data, "b")).json()["id"]
    await env.client.delete(f"/api/files/{a}", headers=env.headers)
    assert await env.svc.maintenance.gc_once() == 0  # still referenced by b
    assert (await env.download(b)).content == data
    await env.client.delete(f"/api/files/{b}", headers=env.headers)
    assert await env.svc.maintenance.gc_once() == 2
    health = [await env.svc.cluster.call(n, "GET", "/health") for n in env.nodes]
    assert all(h.json()["chunks"] == 0 for h in health)


async def test_signed_download_link(env):
    fid = (await env.upload(b"link me" * 50, "l.txt")).json()["id"]
    url = (await env.client.post(f"/api/files/{fid}/link", headers=env.headers)).json()["url"]
    anon = await env.client.get(url)  # no Authorization header, the token is in the URL
    assert anon.status_code == 200 and anon.content == b"link me" * 50
    assert (await env.client.get(f"/api/files/{fid}/download?t=garbage")).status_code == 401


async def test_replication_factor_is_validated(env):
    assert (await env.upload(b"x", "bad", n=9)).status_code == 422
    assert (await env.upload(b"x", "bad", n=2, w=3)).status_code == 422
