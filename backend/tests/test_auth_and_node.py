import hashlib

import httpx

from hivestore.coordinator import auth
from hivestore.node.app import create_app as create_node_app


def test_scrypt_hashes_are_salted_and_verifiable():
    a, b = auth.hash_password("hunter22"), auth.hash_password("hunter22")
    assert a != b  # unique salt per hash
    assert auth.verify_password("hunter22", a)
    assert not auth.verify_password("wrong", a)
    assert not auth.verify_password("x", "garbage")


def test_jwt_purpose_is_enforced():
    user = {"id": 1, "username": "u", "is_admin": False}
    tok = auth.issue_token("s" * 32, 60, user, purpose="download", fid=3)
    assert auth.decode_token("s" * 32, tok, purpose="download")["fid"] == 3
    assert auth.decode_token("s" * 32, tok) is None  # a download link can't be used as a login token
    assert auth.decode_token("o" * 32, tok, purpose="download") is None
    assert auth.decode_token("s" * 32, auth.issue_token("s" * 32, -5, user)) is None  # expired


async def test_register_login_and_protected_routes(env):
    anon = await env.client.get("/api/files")
    assert anon.status_code == 401
    bad = await env.client.post("/api/auth/login", json={"username": "admin", "password": "nope-nope"})
    assert bad.status_code == 401
    ok = await env.client.post("/api/auth/login", json={"username": "admin", "password": "admin-pass"})
    assert ok.status_code == 200 and ok.json()["user"]["is_admin"] is True
    dup = await env.client.post("/api/auth/register", json={"username": "admin", "password": "another-pass"})
    assert dup.status_code == 409
    weak = await env.client.post("/api/auth/register", json={"username": "bob", "password": "123"})
    assert weak.status_code == 422
    stored = env.svc.db.user_by_name("admin")["pw_hash"]
    assert stored.startswith("scrypt$") and "admin-pass" not in stored


async def test_users_cannot_see_each_others_files_and_only_admin_gets_chaos(env):
    bob = await env.register("bob", "bobs-password")
    r = await env.upload(b"hello world" * 100, "secret.txt")
    fid = r.json()["id"]
    assert (await env.client.get(f"/api/files/{fid}", headers=bob)).status_code == 404
    assert (await env.download(fid, headers=bob)).status_code == 404
    assert (await env.chaos("fail", "node1", headers=bob)).status_code == 403


async def test_node_rejects_path_traversal_bad_token_and_corrupt_uploads(tmp_path):
    app = create_node_app("n", tmp_path / "n", "tok")
    c = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://n")
    h = {"x-cluster-token": "tok"}
    assert (await c.get("/chunks/x", headers=h)).status_code == 400
    assert (await c.get("/chunks/..%2F..%2Fetc%2Fpasswd", headers=h)).status_code in (400, 404)
    assert (await c.get("/chunks/" + "a" * 64)).status_code == 401  # missing token
    data = b"payload"
    good = hashlib.sha256(data).hexdigest()
    assert (await c.put("/chunks/" + "b" * 64, content=data, headers=h)).status_code == 400  # hash lies
    assert (await c.put(f"/chunks/{good}", content=data, headers=h)).status_code == 200
    assert (await c.get(f"/chunks/{good}", headers=h)).content == data
    await c.aclose()
