import pytest

from hivestore.coordinator.app import create_app
from hivestore.coordinator.coldstore import LocalColdStore, S3ColdStore
from hivestore.coordinator.config import Settings


def test_production_refuses_dev_secrets(monkeypatch, tmp_path):
    monkeypatch.setenv("HIVESTORE_ENV", "production")
    with pytest.raises(RuntimeError, match="dev secrets"):
        create_app(
            Settings(db_path=str(tmp_path / "a.db"), background_tasks=False), cold_store=LocalColdStore(tmp_path)
        )
    ok = Settings(db_path=str(tmp_path / "b.db"), jwt_secret="x" * 40, cluster_token="y" * 40, background_tasks=False)
    assert create_app(ok, cold_store=LocalColdStore(tmp_path)) is not None


async def test_s3_cold_store_creates_bucket_lazily_and_roundtrips():
    class NoSuchKey(Exception):
        pass

    class FakeS3:
        exceptions = type("E", (), {"NoSuchKey": NoSuchKey})
        objects: dict = {}
        buckets: set = set()
        head_calls = 0

        def head_bucket(self, Bucket):  # noqa: N803
            FakeS3.head_calls += 1
            if Bucket not in self.buckets:
                raise RuntimeError("404")

        def create_bucket(self, Bucket):  # noqa: N803
            self.buckets.add(Bucket)

        def put_object(self, Bucket, Key, Body):  # noqa: N803
            self.objects[(Bucket, Key)] = Body

        def get_object(self, Bucket, Key):  # noqa: N803
            if (Bucket, Key) not in self.objects:
                raise NoSuchKey()
            body = self.objects[(Bucket, Key)]
            return {"Body": type("B", (), {"read": lambda self_: body})()}

        def delete_object(self, Bucket, Key):  # noqa: N803
            self.objects.pop((Bucket, Key), None)

    store = S3ColdStore.__new__(S3ColdStore)  # bypass boto3 client construction
    store.bucket, store._ready, store._s3 = "hivestore-cold", False, FakeS3()
    assert FakeS3.head_calls == 0  # constructing the store never touches the network
    await store.put("a" * 64, b"data")
    assert await store.get("a" * 64) == b"data"
    assert await store.get("b" * 64) is None
    await store.delete("a" * 64)
    assert await store.get("a" * 64) is None
    assert FakeS3.head_calls == 1  # bucket existence checked once, then cached
