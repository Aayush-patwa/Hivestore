"""Cold tier: an object store for chunks that haven't been read for a while.

`LocalColdStore` (a directory) is the zero-setup default; `S3ColdStore` talks to anything that
speaks the S3 API: AWS S3, Cloudflare R2, or MinIO in docker-compose.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Protocol

from hivestore.common import is_valid_hash


class ColdStore(Protocol):
    name: str

    async def put(self, chunk_id: str, data: bytes) -> None: ...
    async def get(self, chunk_id: str) -> bytes | None: ...
    async def delete(self, chunk_id: str) -> None: ...


class LocalColdStore:
    name = "local-dir"

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, chunk_id: str) -> Path:
        if not is_valid_hash(chunk_id):
            raise ValueError("invalid chunk id")
        return self.root / chunk_id

    async def put(self, chunk_id: str, data: bytes) -> None:
        await asyncio.to_thread(self._path(chunk_id).write_bytes, data)

    async def get(self, chunk_id: str) -> bytes | None:
        try:
            return await asyncio.to_thread(self._path(chunk_id).read_bytes)
        except FileNotFoundError:
            return None

    async def delete(self, chunk_id: str) -> None:
        await asyncio.to_thread(self._path(chunk_id).unlink, True)


class S3ColdStore:
    name = "s3"

    def __init__(self, endpoint: str, bucket: str, access_key: str, secret_key: str, region: str) -> None:
        import boto3  # imported lazily so the default install path stays light
        from botocore.config import Config

        self.bucket = bucket
        self._ready = False
        self._s3 = boto3.client(
            "s3",
            endpoint_url=endpoint or None,
            aws_access_key_id=access_key or None,
            aws_secret_access_key=secret_key or None,
            region_name=region,
            config=Config(
                retries={"max_attempts": 3}, connect_timeout=3, read_timeout=15, s3={"addressing_style": "path"}
            ),
        )

    def _ensure_bucket(self) -> None:
        """Created lazily, so the coordinator can boot before MinIO is up and still start cleanly."""
        if self._ready:
            return
        try:
            self._s3.head_bucket(Bucket=self.bucket)
        except Exception:
            self._s3.create_bucket(Bucket=self.bucket)
        self._ready = True

    async def put(self, chunk_id: str, data: bytes) -> None:
        def _put() -> None:
            self._ensure_bucket()
            self._s3.put_object(Bucket=self.bucket, Key=f"chunks/{chunk_id}", Body=data)

        await asyncio.to_thread(_put)

    async def get(self, chunk_id: str) -> bytes | None:
        def _get() -> bytes | None:
            self._ensure_bucket()
            try:
                return self._s3.get_object(Bucket=self.bucket, Key=f"chunks/{chunk_id}")["Body"].read()
            except self._s3.exceptions.NoSuchKey:
                return None

        return await asyncio.to_thread(_get)

    async def delete(self, chunk_id: str) -> None:
        def _delete() -> None:
            self._ensure_bucket()
            self._s3.delete_object(Bucket=self.bucket, Key=f"chunks/{chunk_id}")

        await asyncio.to_thread(_delete)


def build_cold_store(settings) -> ColdStore:
    if settings.cold_backend == "s3":
        return S3ColdStore(
            settings.s3_endpoint, settings.s3_bucket, settings.s3_access_key, settings.s3_secret_key, settings.s3_region
        )
    return LocalColdStore(settings.cold_dir)
