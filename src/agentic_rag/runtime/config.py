"""Environment-backed settings with production safety checks."""

import json
import math
import os
from dataclasses import dataclass
from pathlib import Path

from agentic_rag.data_platform.object_storage import S3ObjectStoreConfig
from agentic_rag.data_platform.remote_cleaning import RemoteCleaningConfig
from agentic_rag.data_platform.remote_ocr import RemoteOCRConfig
from agentic_rag.runtime.cleaning import cleaning_from_env
from agentic_rag.runtime.ocr import ocr_from_env
from agentic_rag.runtime.originals import original_s3_from_env
from agentic_rag.runtime.publication import (
    PipesHubPublicationConfig,
    publication_from_env,
)


def _workspace_admins(raw: str) -> frozenset[tuple[str, str]]:
    """Parse server-managed tenant/user pairs, rejecting malformed defaults."""

    try:
        values = json.loads(raw)
        if not isinstance(values, list):
            raise TypeError
        pairs = set()
        for value in values:
            if not (
                isinstance(value, list)
                and len(value) == 2
                and all(
                    isinstance(part, str) and part and part == part.strip()
                    for part in value
                )
            ):
                raise ValueError
            pairs.add((value[0], value[1]))
        return frozenset(pairs)
    except (TypeError, ValueError):
        raise ValueError(
            "AGENTIC_RAG_WORKSPACE_ADMINS must contain tenant/user pairs"
        ) from None


@dataclass(frozen=True, slots=True)
class AppSettings:
    """Validated settings used by the HTTP application factory."""

    environment: str = "development"
    database_path: str = "data/agentic_rag.db"
    database_url: str | None = None
    database_connect_retries: int = 5
    database_connect_retry_delay_seconds: float = 1.0
    qdrant_url: str | None = None
    qdrant_collection: str = "agentic_rag_chunks"
    qdrant_api_key: str | None = None
    qdrant_startup_retries: int = 5
    qdrant_startup_retry_delay_seconds: float = 1.0
    embedding_url: str | None = None
    embedding_model: str | None = None
    embedding_api_key: str | None = None
    embedding_dimension: int | None = None
    queue_url: str | None = None
    queue_stream: str = "agentic-rag:processing"
    queue_group: str = "agentic-rag-workers"
    queue_consumer: str = "worker-1"
    queue_reclaim_idle_ms: int = 60_000
    processing_lease_seconds: float = 120
    original_s3: S3ObjectStoreConfig | None = None
    original_grace_seconds: float = 3600
    original_recheck_seconds: float = 86400
    remote_cleaning: RemoteCleaningConfig | None = None
    pipeshub_publication: PipesHubPublicationConfig | None = None
    require_remote_index: bool = False
    source_collection_bindings_file: str | None = None
    remote_ocr: RemoteOCRConfig | None = None
    auth_mode: str = "header"
    auth_secret: str | None = None
    cors_origins: tuple[str, ...] = ()
    docs_enabled: bool = True
    queue_delete_after_ack: bool = False
    long_horizon_db_path: str | None = None
    workspace_admins: frozenset[tuple[str, str]] = frozenset()

    @classmethod
    def from_env(cls) -> "AppSettings":
        environment = os.getenv("AGENTIC_RAG_ENV", "development").lower()
        auth_mode = os.getenv(
            "AGENTIC_RAG_AUTH_MODE",
            "header" if environment != "production" else "bearer",
        )
        origins = tuple(
            item.strip()
            for item in os.getenv("AGENTIC_RAG_CORS_ORIGINS", "").split(",")
            if item.strip()
        )
        settings = cls(
            environment=environment,
            database_path=os.getenv("AGENTIC_RAG_DATABASE_PATH", "data/agentic_rag.db"),
            database_url=os.getenv("AGENTIC_RAG_DATABASE_URL") or None,
            long_horizon_db_path=os.getenv("AGENTIC_RAG_LONG_HORIZON_DB_PATH") or None,
            workspace_admins=_workspace_admins(
                os.getenv("AGENTIC_RAG_WORKSPACE_ADMINS", "[]")
            ),
            database_connect_retries=_int_or_default(
                "AGENTIC_RAG_DATABASE_CONNECT_RETRIES", 5
            ),
            database_connect_retry_delay_seconds=_float_or_default(
                "AGENTIC_RAG_DATABASE_CONNECT_RETRY_DELAY_SECONDS", 1.0
            ),
            qdrant_url=os.getenv("AGENTIC_RAG_QDRANT_URL") or None,
            qdrant_collection=os.getenv(
                "AGENTIC_RAG_QDRANT_COLLECTION", "agentic_rag_chunks"
            ),
            qdrant_api_key=os.getenv("AGENTIC_RAG_QDRANT_API_KEY") or None,
            qdrant_startup_retries=_int_or_default(
                "AGENTIC_RAG_QDRANT_STARTUP_RETRIES", 5
            ),
            qdrant_startup_retry_delay_seconds=_float_or_default(
                "AGENTIC_RAG_QDRANT_STARTUP_RETRY_DELAY_SECONDS", 1.0
            ),
            embedding_url=os.getenv("AGENTIC_RAG_EMBEDDING_URL") or None,
            embedding_model=os.getenv("AGENTIC_RAG_EMBEDDING_MODEL") or None,
            embedding_api_key=os.getenv("AGENTIC_RAG_EMBEDDING_API_KEY") or None,
            embedding_dimension=_optional_int("AGENTIC_RAG_EMBEDDING_DIMENSION"),
            queue_url=os.getenv("AGENTIC_RAG_QUEUE_URL") or None,
            queue_stream=os.getenv(
                "AGENTIC_RAG_QUEUE_STREAM", "agentic-rag:processing"
            ),
            queue_group=os.getenv("AGENTIC_RAG_QUEUE_GROUP", "agentic-rag-workers"),
            queue_consumer=os.getenv("AGENTIC_RAG_QUEUE_CONSUMER", "worker-1"),
            queue_reclaim_idle_ms=_int_or_default(
                "AGENTIC_RAG_QUEUE_RECLAIM_IDLE_MS", 60_000
            ),
            queue_delete_after_ack=os.getenv(
                "AGENTIC_RAG_QUEUE_DELETE_AFTER_ACK", "false"
            ).lower()
            == "true",
            processing_lease_seconds=_float_or_default(
                "AGENTIC_RAG_PROCESSING_LEASE_SECONDS", 120
            ),
            original_s3=original_s3_from_env(),
            original_grace_seconds=_float_or_default(
                "AGENTIC_RAG_ORIGINAL_GRACE_SECONDS", 3600
            ),
            original_recheck_seconds=_float_or_default(
                "AGENTIC_RAG_ORIGINAL_RECHECK_SECONDS", 86400
            ),
            remote_cleaning=cleaning_from_env(),
            remote_ocr=ocr_from_env(),
            pipeshub_publication=publication_from_env(),
            source_collection_bindings_file=os.getenv(
                "AGENTIC_RAG_SOURCE_COLLECTION_BINDINGS_FILE"
            )
            or None,
            require_remote_index=os.getenv(
                "AGENTIC_RAG_REQUIRE_REMOTE_INDEX", "false"
            ).lower()
            == "true",
            auth_mode=auth_mode,
            auth_secret=os.getenv("AGENTIC_RAG_AUTH_SECRET"),
            cors_origins=origins,
            docs_enabled=os.getenv(
                "AGENTIC_RAG_DOCS_ENABLED",
                "false" if environment == "production" else "true",
            ).lower()
            == "true",
        )
        settings.validate()
        return settings

    def validate(self) -> None:
        """Reject unsafe production combinations before serving requests."""

        for name, duration in (
            ("AGENTIC_RAG_ORIGINAL_GRACE_SECONDS", self.original_grace_seconds),
            ("AGENTIC_RAG_ORIGINAL_RECHECK_SECONDS", self.original_recheck_seconds),
        ):
            if not math.isfinite(duration) or duration <= 0:
                raise ValueError(f"{name} must be finite and positive")
        if self.environment == "production":
            if self.auth_mode != "bearer":
                raise ValueError("production requires AGENTIC_RAG_AUTH_MODE=bearer")
            if not self.auth_secret or len(self.auth_secret) < 32:
                raise ValueError(
                    "production requires a 32-character AGENTIC_RAG_AUTH_SECRET"
                )
            if not self.cors_origins:
                raise ValueError(
                    "production requires an explicit CORS origin allowlist"
                )
            if not self.database_url:
                raise ValueError(
                    "production requires AGENTIC_RAG_DATABASE_URL; "
                    "SQLite is limited to local or single-node deployments"
                )
            if self.docs_enabled:
                raise ValueError("production requires AGENTIC_RAG_DOCS_ENABLED=false")
        if self.auth_mode not in {"header", "bearer"}:
            raise ValueError("AGENTIC_RAG_AUTH_MODE must be header or bearer")
        if self.database_url is not None and not self.database_url.strip():
            raise ValueError("AGENTIC_RAG_DATABASE_URL must not be empty")
        if self.database_connect_retries < 0:
            raise ValueError(
                "AGENTIC_RAG_DATABASE_CONNECT_RETRIES must not be negative"
            )
        if self.database_connect_retry_delay_seconds < 0:
            raise ValueError(
                "AGENTIC_RAG_DATABASE_CONNECT_RETRY_DELAY_SECONDS must not be negative"
            )
        if self.qdrant_startup_retries < 0:
            raise ValueError("AGENTIC_RAG_QDRANT_STARTUP_RETRIES must not be negative")
        if self.qdrant_startup_retry_delay_seconds < 0:
            raise ValueError(
                "AGENTIC_RAG_QDRANT_STARTUP_RETRY_DELAY_SECONDS must not be negative"
            )
        if self.require_remote_index and not (
            self.qdrant_url or self.pipeshub_publication
        ):
            raise ValueError("A remote Qdrant or managed PipesHub index is required")
        if self.qdrant_url is not None:
            if self.pipeshub_publication is not None:
                raise ValueError("Select one data-platform index publisher")
            if not self.qdrant_url.strip():
                raise ValueError("AGENTIC_RAG_QDRANT_URL must not be empty")
            if not self.qdrant_collection.strip():
                raise ValueError("AGENTIC_RAG_QDRANT_COLLECTION must not be empty")
            if not self.embedding_url or not self.embedding_model:
                raise ValueError(
                    "Qdrant requires AGENTIC_RAG_EMBEDDING_URL and "
                    "AGENTIC_RAG_EMBEDDING_MODEL"
                )
            if not self.embedding_dimension or self.embedding_dimension <= 0:
                raise ValueError(
                    "Qdrant requires a positive AGENTIC_RAG_EMBEDDING_DIMENSION"
                )
        if self.database_path != ":memory:" and not Path(self.database_path).name:
            raise ValueError("database path must point to a file")
        if self.queue_reclaim_idle_ms < 0:
            raise ValueError("AGENTIC_RAG_QUEUE_RECLAIM_IDLE_MS must not be negative")
        if (
            not math.isfinite(self.processing_lease_seconds)
            or self.processing_lease_seconds <= 0
        ):
            raise ValueError(
                "AGENTIC_RAG_PROCESSING_LEASE_SECONDS must be finite and positive"
            )


def _optional_int(name: str) -> int | None:
    value = os.getenv(name)
    if value is None or not value.strip():
        return None
    try:
        return int(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc


def _int_or_default(name: str, default: int) -> int:
    value = _optional_int(name)
    return default if value is None else value


def _float_or_default(name: str, default: float) -> float:
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    try:
        return float(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number") from exc
