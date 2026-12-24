"""Coordinator settings, read from environment variables so Docker/CI/cloud can tune them."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _parse_nodes(raw: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in filter(None, (p.strip() for p in raw.split(","))):
        node_id, _, url = item.partition("=")
        out[node_id.strip()] = url.strip().rstrip("/")
    return out


@dataclass
class Settings:
    node_urls: dict[str, str] = field(default_factory=dict)
    standby_urls: dict[str, str] = field(default_factory=dict)
    cluster_token: str = "dev-cluster-token"
    jwt_secret: str = "dev-jwt-secret-change-me-0123456789"
    jwt_ttl: int = 12 * 3600
    db_path: str = "hivestore.db"

    chunk_size: int = 1024 * 1024
    default_n: int = 3
    default_w: int = 2
    vnodes: int = 64

    node_timeout: float = 5.0
    heartbeat_interval: float = 2.0
    heartbeat_timeout: float = 1.0
    down_after: int = 2  # consecutive failures before a node is declared down
    repair_grace: float = 10.0  # seconds a node may be down before its data is re-replicated
    repair_interval: float = 5.0
    scrub_interval: float = 60.0
    tier_interval: float = 30.0
    cold_after: float = 3600.0  # seconds without access before a chunk moves to cold storage
    gc_grace: float = 30.0
    orphan_grace: float = 300.0

    cold_backend: str = "local"  # "local" (directory) or "s3" (MinIO / AWS S3 / R2)
    cold_dir: str = "cold-store"
    s3_endpoint: str = ""
    s3_bucket: str = "hivestore-cold"
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_region: str = "us-east-1"

    background_tasks: bool = True
    cors_origins: list[str] = field(default_factory=lambda: ["http://localhost:5173"])

    @classmethod
    def from_env(cls) -> Settings:
        e = os.environ.get
        return cls(
            node_urls=_parse_nodes(e("NODES", "")),
            standby_urls=_parse_nodes(e("STANDBY_NODES", "")),
            cluster_token=e("CLUSTER_TOKEN", cls.cluster_token),
            jwt_secret=e("JWT_SECRET", cls.jwt_secret),
            db_path=e("DB_PATH", cls.db_path),
            chunk_size=int(e("CHUNK_SIZE", cls.chunk_size)),
            default_n=int(e("DEFAULT_N", cls.default_n)),
            default_w=int(e("DEFAULT_W", cls.default_w)),
            vnodes=int(e("VNODES", cls.vnodes)),
            heartbeat_interval=float(e("HEARTBEAT_INTERVAL", cls.heartbeat_interval)),
            repair_grace=float(e("REPAIR_GRACE", cls.repair_grace)),
            repair_interval=float(e("REPAIR_INTERVAL", cls.repair_interval)),
            scrub_interval=float(e("SCRUB_INTERVAL", cls.scrub_interval)),
            tier_interval=float(e("TIER_INTERVAL", cls.tier_interval)),
            cold_after=float(e("COLD_AFTER", cls.cold_after)),
            cold_backend=e("COLD_BACKEND", cls.cold_backend),
            cold_dir=e("COLD_DIR", cls.cold_dir),
            s3_endpoint=e("S3_ENDPOINT", ""),
            s3_bucket=e("S3_BUCKET", cls.s3_bucket),
            s3_access_key=e("S3_ACCESS_KEY", ""),
            s3_secret_key=e("S3_SECRET_KEY", ""),
            s3_region=e("S3_REGION", cls.s3_region),
            cors_origins=[o for o in e("CORS_ORIGINS", "http://localhost:5173").split(",") if o],
        )
