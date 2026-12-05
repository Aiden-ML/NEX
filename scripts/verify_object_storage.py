"""Exercise the original-byte S3 port on an isolated, disposable bucket.

stdin JSON: endpoint,bucket,access_key_id,secret_access_key,region. Use only an
operator-created test service/bucket. Creates two synthetic tenant keys and
removes just those keys in finally; never creates buckets or Docker resources.
This checks the adapter, not catalog transactions or a complete remote intake.
"""

import hashlib
import json
import sys
from uuid import uuid4

from agentic_rag.data_platform.object_storage import (
    ObjectConflictError,
    ObjectIntegrityError,
    ObjectNotFoundError,
    ObjectStoreUnsupportedError,
    ObjectTooLargeError,
    S3ObjectStore,
)


def verify(configuration: dict) -> dict:
    """Check real conditional writes, isolation, integrity, limits and scoped deletion."""
    identity = uuid4().hex
    tenants = (f"originals-a-{identity}", f"originals-b-{identity}")
    content = "Synthetic immutable original\x00中文".encode()
    digest = hashlib.sha256(content).hexdigest()
    store = S3ObjectStore(**configuration)
    checks = {}
    try:
        first = store.put(tenants[0], identity, content, "application/octet-stream")
        checks["original_roundtrip_and_digest"] = (
            store.read(
                tenants[0], identity, max_bytes=len(content), expected_sha256=digest
            )
            == content
            and first.sha256 == digest
            and first.size_bytes == len(content)
        )
        checks["identical_retry_is_immutable"] = (
            store.put(tenants[0], identity, content, "text/plain") == first
        )
        try:
            store.put(tenants[0], identity, b"changed", "application/octet-stream")
            checks["conflicting_write_refused"] = False
        except ObjectConflictError:
            checks["conflicting_write_refused"] = True
        checks["conflict_keeps_original"] = (
            store.read(
                tenants[0], identity, max_bytes=len(content), expected_sha256=digest
            )
            == content
        )
        for name, tenant, limit, expected_hash, error_type in (
            (
                "tenant_cannot_read_other_original",
                tenants[1],
                len(content),
                digest,
                ObjectNotFoundError,
            ),
            ("actual_read_size_is_bounded", tenants[0], 3, digest, ObjectTooLargeError),
            (
                "actual_bytes_verify_trusted_digest",
                tenants[0],
                len(content),
                "0" * 64,
                ObjectIntegrityError,
            ),
        ):
            try:
                store.read(
                    tenant, identity, max_bytes=limit, expected_sha256=expected_hash
                )
                checks[name] = False
            except error_type:
                checks[name] = True
        second = store.put(tenants[1], identity, content, "application/octet-stream")
        checks["same_object_id_has_distinct_tenant_keys"] = first.key != second.key
        store.delete(tenants[0], identity)
        store.delete(tenants[0], identity)
        try:
            store.read(
                tenants[0], identity, max_bytes=len(content), expected_sha256=digest
            )
            checks["delete_is_idempotent_and_absent"] = False
        except ObjectNotFoundError:
            checks["delete_is_idempotent_and_absent"] = True
        checks["deletion_preserves_other_tenant"] = (
            store.read(
                tenants[1], identity, max_bytes=len(content), expected_sha256=digest
            )
            == content
        )
    except ObjectStoreUnsupportedError:
        absent = []
        for tenant in tenants:
            try:
                store.read(
                    tenant, identity, max_bytes=len(content), expected_sha256=digest
                )
                absent.append(False)
            except ObjectNotFoundError:
                absent.append(True)
        return {
            "passed": False,
            "compatible": False,
            "safe_rejection": all(absent),
            "original_keys_not_created": all(absent),
            "error_type": "ObjectStoreUnsupportedError",
            "scope": "incompatible_provider_not_accepted_for_originals",
        }
    except Exception:
        print(json.dumps({"completed_checks": checks}), file=sys.stderr)
        raise
    finally:
        try:
            for tenant in tenants:
                store.delete(tenant, identity)
        finally:
            store.close()
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "scope": "s3_adapter_only_not_intake_transaction",
    }


if __name__ == "__main__":
    try:
        report = verify(json.loads(sys.stdin.readline()))
    except Exception as exc:  # noqa: BLE001 - credentials and provider errors stay private
        report = {"passed": False, "error_type": type(exc).__name__}
    print(json.dumps(report))
    sys.exit(0 if report["passed"] else 1)
