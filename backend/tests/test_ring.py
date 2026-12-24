import hashlib

from hivestore.coordinator.ring import HashRing


def keys(count: int) -> list[str]:
    return [hashlib.sha256(str(i).encode()).hexdigest() for i in range(count)]


def test_lookup_returns_n_distinct_nodes():
    ring = HashRing(64)
    for n in ("a", "b", "c", "d"):
        ring.add_node(n)
    for k in keys(200):
        owners = ring.lookup(k, 3)
        assert len(owners) == 3 and len(set(owners)) == 3


def test_lookup_is_deterministic_and_respects_allowed():
    ring = HashRing(64)
    for n in ("a", "b", "c", "d"):
        ring.add_node(n)
    k = keys(1)[0]
    assert ring.lookup(k, 2) == ring.lookup(k, 2)
    assert "b" not in ring.lookup(k, 3, allowed={"a", "c", "d"})
    assert len(ring.lookup(k, 3, allowed={"a", "c"})) == 2  # can't invent nodes that aren't allowed


def test_load_is_reasonably_even():
    ring = HashRing(64)
    for n in ("a", "b", "c", "d"):
        ring.add_node(n)
    counts = {n: 0 for n in "abcd"}
    for k in keys(8000):
        counts[ring.lookup(k, 1)[0]] += 1
    for share in counts.values():
        assert 0.15 < share / 8000 < 0.36


def test_adding_a_node_only_moves_keys_to_the_new_node():
    ring = HashRing(64)
    for n in ("a", "b", "c", "d"):
        ring.add_node(n)
    ks = keys(6000)
    before = {k: ring.lookup(k, 1)[0] for k in ks}
    ring.add_node("e")
    moved = [k for k in ks if ring.lookup(k, 1)[0] != before[k]]
    assert all(ring.lookup(k, 1)[0] == "e" for k in moved)  # the defining property of consistent hashing
    assert 0.08 < len(moved) / len(ks) < 0.35  # ~1/5 expected, vs ~80% for hash % N


def test_remove_node():
    ring = HashRing(8)
    ring.add_node("a")
    ring.add_node("b")
    ring.remove_node("a")
    assert ring.nodes == {"b"}
