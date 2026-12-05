"""Environment parsing and fail-closed construction of remote original storage."""

import os
from contextlib import ExitStack

from agentic_rag.data_platform.object_storage import S3ObjectStore, S3ObjectStoreConfig


def original_s3_from_env() -> S3ObjectStoreConfig | None:
    """Return optional S3 settings; reject partial credentials without their values.

    Empty required fields disable remote storage only when all are empty. Store
    identity and prefix have defaults and do not enable remote storage alone.
    """
    required = ("ENDPOINT", "BUCKET", "REGION", "ACCESS_KEY_ID", "SECRET_ACCESS_KEY")
    values = {
        name: os.getenv(f"AGENTIC_RAG_ORIGINAL_S3_{name}", "") for name in required
    }
    if not any(values.values()):
        return None
    if not all(value.strip() for value in values.values()):
        raise ValueError(
            "Original S3 endpoint, bucket, region, access key and secret key "
            "must be configured together"
        )
    return S3ObjectStoreConfig(
        endpoint=values["ENDPOINT"],
        bucket=values["BUCKET"],
        region=values["REGION"],
        access_key_id=values["ACCESS_KEY_ID"],
        secret_access_key=values["SECRET_ACCESS_KEY"],
        store_id=os.getenv("AGENTIC_RAG_ORIGINAL_S3_STORE_ID") or "s3",
        prefix=os.getenv("AGENTIC_RAG_ORIGINAL_S3_PREFIX") or "agentic-rag/originals",
    )


def build_original_store(config: S3ObjectStoreConfig) -> S3ObjectStore:
    """Create an owned adapter and verify conditional writes before returning it.

    Probe failures abort startup and close the adapter's owned SDK client. On
    success ownership transfers to the caller, which must close the adapter.
    """
    with ExitStack() as cleanup:
        store = S3ObjectStore(
            endpoint=config.endpoint,
            bucket=config.bucket,
            access_key_id=config.access_key_id,
            secret_access_key=config.secret_access_key,
            region=config.region,
            store_id=config.store_id,
            prefix=config.prefix,
        )
        cleanup.callback(store.close)
        store.verify_conditional_writes()
        cleanup.pop_all()
        return store
