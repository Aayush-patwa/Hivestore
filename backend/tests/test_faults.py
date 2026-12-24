"""Fault-injection tests: the heart of the project's claims."""

import hashlib

from conftest import CHUNK, blob


async def test_download_survives_one_node_crash_with_zero_data_loss(env):
    data = blob(CHUNK * 6)
    fid = (await env.upload(data, "important.bin", n=3, w=2)).json()["id"]
    await env.chaos("fail", "node1")
    r = await env.download(fid)
    assert r.status_code == 200 and r.content == data


async def test_download_survives_two_of_three_nodes_down(env):
    data = blob(CHUNK * 3)
    fid = (await env.upload(data, "x.bin", n=3, w=2)).json()["id"]
    await env.chaos("fail", "node1")
    await env.chaos("fail", "node2")
    assert (await env.download(fid)).content == data


async def test_download_fails_cleanly_when_every_replica_is_gone(env):
    fid = (await env.upload(blob(CHUNK * 2), "x.bin", n=2, w=2)).json()["id"]
    for n in env.nodes:
        await env.chaos("fail", n)
    r = await env.download(fid)
    assert r.status_code == 503 and r.json()["code"] == "unavailable"  # explicit error, never wrong data
    await env.chaos("revive", "node1")
    await env.chaos("revive", "node2")
    await env.chaos("revive", "node3")
    assert (await env.download(fid)).status_code == 200  # nothing was lost, just unreachable


async def test_failover_is_reported_once_per_download(env):
    fid = (await env.upload(blob(CHUNK * 4), "x.bin")).json()["id"]
    await env.chaos("fail", "node2")
    await env.download(fid)
    events = [e for e in env.svc.bus.recent(300) if e["type"] == "failover"]
    assert len(events) == 1 and events[0]["data"]["count"] == 4  # one summary, not one per chunk


async def test_durability_reflects_degraded_replication_not_zero(env):
    await env.upload(blob(CHUNK * 3, 29), "x.bin", n=3, w=2)
    await env.chaos("fail", "node1")
    snap = (await env.client.get("/api/state", headers=env.headers)).json()["stats"]
    assert snap["chunks_under_replicated"] == 3 and snap["chunks_unavailable"] == 0
    assert 60 < snap["durability"] < 70  # 2 of 3 copies alive = 66.7%, not 0%


async def test_node_crash_in_the_middle_of_an_upload(env):
    """node2 dies after the 3rd chunk write. W=2 of N=3 means the upload must still succeed."""
    puts = {"n": 0}

    async def kill_node2_after_three_puts(request):
        if request.method == "PUT" and request.url.host == "node2":
            puts["n"] += 1
            if puts["n"] == 4:
                await env.svc.cluster.fail_node("node2")

    env.transport.hooks.append(kill_node2_after_three_puts)
    data = blob(CHUNK * 8)
    r = await env.upload(data, "big.bin", n=3, w=2)
    assert r.status_code == 201, r.text
    env.transport.hooks.clear()
    assert (await env.download(r.json()["id"])).content == data
    snap = (await env.client.get("/api/state", headers=env.headers)).json()
    assert snap["stats"]["chunks_under_replicated"] > 0  # some chunks only reached 2 replicas...


async def test_quorum_blocks_writes_during_a_partition_and_nothing_is_committed(env):
    await env.client.post("/api/chaos/partition", json={"isolated": ["node2", "node3"]}, headers=env.headers)
    r = await env.upload(blob(CHUNK * 2), "nope.bin", n=3, w=2)
    assert r.status_code == 503 and r.json()["code"] == "quorum_not_met"
    assert (await env.client.get("/api/files", headers=env.headers)).json() == []  # no half-written file
    lenient = await env.upload(blob(CHUNK * 2, 3), "ok.bin", n=3, w=1)  # W=1 trades consistency for availability
    assert lenient.status_code == 201


async def test_partition_heals_and_repair_restores_full_replication(env):
    await env.client.post("/api/chaos/partition", json={"isolated": ["node2", "node3"]}, headers=env.headers)
    data = blob(CHUNK * 3, 5)
    fid = (await env.upload(data, "ok.bin", n=3, w=1)).json()["id"]
    snap = (await env.client.get("/api/state", headers=env.headers)).json()
    assert snap["stats"]["chunks_under_replicated"] == 3
    await env.chaos("heal")
    await env.svc.maintenance.repair_once()
    snap = (await env.client.get("/api/state", headers=env.headers)).json()
    assert snap["stats"]["chunks_under_replicated"] == 0 and snap["stats"]["durability"] == 100.0
    assert (await env.download(fid)).content == data


async def test_restarted_node_keeps_its_data(env):
    data = blob(CHUNK * 2, 7)
    fid = (await env.upload(data, "persist.bin", n=3, w=3)).json()["id"]
    await env.chaos("fail", "node3")
    await env.chaos("revive", "node3")
    assert env.svc.cluster.nodes["node3"].reachable
    assert hashlib.sha256((await env.download(fid)).content).digest() == hashlib.sha256(data).digest()
