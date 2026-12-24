import httpx
from conftest import CHUNK, blob

from hivestore.node.app import create_app as create_node_app


async def test_self_healing_re_replicates_after_a_node_dies(env4):
    env = env4
    data = blob(CHUNK * 8, 3)
    fid = (await env.upload(data, "heal.bin", n=3, w=2)).json()["id"]
    await env.chaos("fail", "node1")
    await env.beat()

    # inside the grace period nothing moves (avoids thrashing on a brief blip)
    await env.svc.maintenance.repair_once()
    snap = (await env.client.get("/api/state", headers=env.headers)).json()
    assert snap["stats"]["chunks_under_replicated"] > 0

    env.clock.advance(60)  # node1 has now been down longer than repair_grace
    stats = await env.svc.maintenance.repair_once()
    assert stats["repaired"] > 0
    snap = (await env.client.get("/api/state", headers=env.headers)).json()
    assert snap["stats"]["chunks_under_replicated"] == 0 and snap["stats"]["durability"] == 100.0

    # every chunk is back to 3 live copies on nodes other than the dead one
    for c in snap["chunks"]:
        assert len(c["live"]) == 3 and "node1" not in c["live"]
    assert (await env.download(fid)).content == data


async def test_bit_rot_is_detected_on_read_and_repaired_by_scrub(env):
    data = blob(CHUNK * 4, 9)
    fid = (await env.upload(data, "rot.bin", n=3, w=3)).json()["id"]
    r = await env.chaos("corrupt", "node1")
    assert r.status_code == 200

    # reads never return corrupt bytes: the checksum fails and another replica serves the chunk
    assert (await env.download(fid)).content == data

    # a second chunk rots; this time let the scrubber find it proactively
    await env.chaos("corrupt", "node2")
    stats = await env.svc.maintenance.scrub_once()
    assert stats["corrupt"] >= 1
    snap = (await env.client.get("/api/state", headers=env.headers)).json()
    assert snap["stats"]["chunks_under_replicated"] == 0  # scrub's repair pass restored all 3 copies
    assert (await env.download(fid)).content == data


async def test_scrub_detects_a_wiped_disk(env):
    data = blob(CHUNK * 3, 11)
    fid = (await env.upload(data, "wipe.bin", n=3, w=3)).json()["id"]
    for f in (env.tmp_path / "nodes" / "node2").rglob("*"):
        if f.is_file():
            f.unlink()
    stats = await env.svc.maintenance.scrub_once()
    assert stats["missing"] == 3
    assert (await env.download(fid)).content == data


async def test_scale_out_rebalances_with_minimal_movement(env4):
    env = env4
    data = blob(CHUNK * 40, 13)
    fid = (await env.upload(data, "spread.bin", n=2, w=2)).json()["id"]
    before = {
        c["id"]: set(c["replicas"]) for c in (await env.client.get("/api/state", headers=env.headers)).json()["chunks"]
    }

    env.transport.add_app("node5", env.node_apps["node5"])
    assert (await env.client.post("/api/cluster/nodes/node5/join", headers=env.headers)).status_code == 200
    await env.svc.maintenance.repair_once()

    snap = (await env.client.get("/api/state", headers=env.headers)).json()
    after = {c["id"]: set(c["replicas"]) for c in snap["chunks"]}
    assert len(snap["nodes"]) == 5 and snap["standby"] == []
    moved = sum(1 for k in before if before[k] != after[k])
    assert 0 < moved < len(before) * 0.7  # roughly 2/5 of chunks gain the new node; nowhere near all
    assert all(len(v) == 2 for v in after.values())  # replication factor preserved
    assert any("node5" in v for v in after.values())
    assert (await env.download(fid)).content == data


async def test_cold_tier_demotes_and_promotes_on_read(env):
    data = blob(CHUNK * 3, 17)
    fid = (await env.upload(data, "old.bin")).json()["id"]
    env.clock.advance(7200)  # past cold_after
    assert await env.svc.maintenance.demote_once() == 3
    snap = (await env.client.get("/api/state", headers=env.headers)).json()
    assert snap["stats"]["chunks_cold"] == 3 and all(c["tier"] == "cold" for c in snap["chunks"])
    for nid in env.nodes:  # hot copies were removed from every node
        assert (await env.svc.cluster.call(nid, "GET", "/health")).json()["chunks"] == 0

    assert (await env.download(fid)).content == data  # served from the object store...
    snap = (await env.client.get("/api/state", headers=env.headers)).json()
    assert snap["stats"]["chunks_cold"] == 0  # ...and promoted back to hot nodes


async def test_recently_used_chunks_stay_hot(env):
    await env.upload(blob(CHUNK, 19), "fresh.bin")
    env.clock.advance(60)
    assert await env.svc.maintenance.demote_once() == 0


async def stored_chunks(env) -> int:
    total = 0
    for n in env.nodes:
        total += (await env.svc.cluster.call(n, "GET", "/health")).json()["chunks"]
    return total


async def test_orphans_from_a_failed_upload_are_swept(env):
    """Chunk 1 lands on all 3 nodes, then a partition kills the quorum for chunk 2 -> orphans."""
    seen = {"puts": 0}

    async def partition_after_first_chunk(request):
        if request.method == "PUT":
            seen["puts"] += 1
            if seen["puts"] == 4:  # first chunk fully written (3 PUTs); cut nodes before chunk 2
                env.svc.cluster.set_isolated({"node2", "node3"})

    env.transport.hooks.append(partition_after_first_chunk)
    r = await env.upload(blob(CHUNK * 3, 23), "doomed.bin", n=3, w=3)
    env.transport.hooks.clear()
    assert r.status_code == 503
    assert (await env.client.get("/api/files", headers=env.headers)).json() == []
    await env.chaos("heal")
    orphaned = await stored_chunks(env)
    assert orphaned >= 3  # chunk 1 (x3 replicas) plus whatever part of chunk 2 landed before the cut
    stats = await env.svc.maintenance.scrub_once()
    assert stats["orphans"] == orphaned  # every byte of the failed upload is found and reclaimed
    assert await stored_chunks(env) == 0


async def test_unreachable_standby_node_cannot_join_the_ring_silently(env4):
    r = await env4.client.post("/api/cluster/nodes/ghost/join", headers=env4.headers)
    assert r.status_code == 404
    _ = httpx, create_node_app  # imported for parity with other suites
