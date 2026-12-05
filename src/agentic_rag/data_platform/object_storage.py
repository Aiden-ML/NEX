"""Tenant-scoped immutable originals; independent of catalog and ACL transactions.

Callers authorize access and persist ``StoredObject`` separately. Object ids are
opaque platform ids, never filenames or provider keys. Retry an ambiguous PUT
with the same ids and bytes; this module never retries a write automatically.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from threading import RLock
from typing import Any, Protocol, runtime_checkable
from urllib.parse import urlsplit
from uuid import uuid4

from botocore.exceptions import (
    ChecksumError,
    ClientError,
    FlexibleChecksumError,
    IncompleteReadError,
    ParamValidationError,
)

_DEFAULT_PREFIX = "agentic-rag/originals"
_READ_CHUNK_BYTES = 64 * 1024


class ObjectStoreError(RuntimeError):
    """Safe storage failure; messages omit provider details and object keys."""


class ObjectStoreUnsupportedError(ObjectStoreError):
    """The service cannot demonstrate the required conditional-write semantics."""


class ObjectNotFoundError(ObjectStoreError):
    """The requested tenant-scoped original does not exist."""


class ObjectConflictError(ObjectStoreError):
    """The object id already contains different bytes; nothing was replaced."""


class ObjectTooLargeError(ObjectStoreError):
    """Actual bytes exceed the caller's read limit."""


class ObjectIntegrityError(ObjectStoreError):
    """Actual bytes fail the expected SHA256 or SDK stream integrity check."""


@dataclass(frozen=True, slots=True)
class StoredObject:
    """Persistable reference; SHA256 and size describe the original bytes.

    ``key`` is informational. Port operations always derive their own scoped
    key from tenant/object ids and never accept this field as a delete target.
    """

    store_id: str
    key: str
    size_bytes: int
    sha256: str


@runtime_checkable
class ObjectStore(Protocol):
    """Immutable original-byte port; authorization is the caller's responsibility.

    Nonempty tenant/object ids are hashed without normalization. Invalid input
    raises ValueError before I/O. Storage failures use ObjectStoreError subclasses.
    """

    @property
    def store_id(self) -> str:
        """Stable operator-selected backend identity, shared by API and workers."""
        ...

    def key_for(self, tenant_id: str, object_id: str) -> str:
        """Derive the scoped key without I/O, for durable pre-upload reservation."""
        ...

    def put(
        self, tenant_id: str, object_id: str, content: bytes, content_type: str
    ) -> StoredObject:
        """Create bytes or verify an identical retry; different bytes conflict.

        Empty bytes are valid. Content type is an HTTP header, not identity;
        retrying identical bytes with another type leaves existing headers alone.
        A failed request may already have committed: retry with the same ids.
        """
        ...

    def read(
        self,
        tenant_id: str,
        object_id: str,
        *,
        max_bytes: int,
        expected_sha256: str,
    ) -> bytes:
        """Read at most max_bytes, checking a trusted external SHA256.

        max_bytes is a nonnegative integer, including zero for empty originals.
        expected_sha256 is 64 hexadecimal characters, case insensitive. Missing,
        oversized and corrupt originals raise distinct safe exceptions.
        """
        ...

    def delete(self, tenant_id: str, object_id: str) -> None:
        """Remove only this scoped original; an absent object is success.

        No bucket/key argument is accepted. Other storage failures propagate as
        safe errors. Deletion allows a later PUT of the same object id.
        """
        ...


@dataclass(frozen=True, slots=True)
class S3ObjectStoreConfig:
    """Explicit S3 endpoint and bucket; credentials are excluded from repr.

    HTTP is allowed for supplied internal endpoints. HTTPS always verifies TLS.
    Prefix segments contain only ASCII letters, digits, underscores and hyphens;
    absolute paths, empty segments, dots and traversal are rejected.
    """

    endpoint: str
    bucket: str = field(repr=False)
    access_key_id: str = field(repr=False)
    secret_access_key: str = field(repr=False)
    region: str
    store_id: str = "s3"
    prefix: str = _DEFAULT_PREFIX

    def __post_init__(self) -> None:
        _validate_scope(self.store_id, self.prefix)
        for value in (self.access_key_id, self.secret_access_key, self.region):
            if not isinstance(value, str) or not value.strip():
                raise ValueError("S3 credentials and region must be nonempty")
        if not isinstance(self.bucket, str) or not re.fullmatch(
            r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", self.bucket
        ):
            raise ValueError("S3 bucket must be a plain bucket name")
        try:
            endpoint = urlsplit(self.endpoint)
            is_valid = (
                endpoint.scheme in {"http", "https"}
                and bool(endpoint.hostname)
                and endpoint.port != 0
                and endpoint.username is None
                and endpoint.password is None
                and not endpoint.query
                and not endpoint.fragment
                and not any(character.isspace() for character in self.endpoint)
            )
        except (TypeError, ValueError, AttributeError):
            is_valid = False
        if not is_valid:
            raise ValueError("S3 endpoint must be an explicit HTTP or HTTPS URL")


class S3ObjectStore:
    """S3 conditional-write adapter with bounded reads and safe failures.

    The SDK client uses 5-second connect and 30-second socket-read timeouts,
    verified TLS, path addressing and one request attempt (no automatic retries).
    Injected clients must enforce the same limits; injection is intended for SDK
    fakes/Stubber and also runs the conditional-write gate. Before any original
    PUT, a disposable probe must demonstrate PutObject IfNoneMatch='*' support.
    This is an observed compatibility check, not a guarantee against arbitrary
    provider faults or later behavior changes. Recreate the adapter after changes.
    These socket timeouts are not a whole-operation wall-clock deadline.
    """

    def __init__(
        self,
        endpoint: str,
        bucket: str,
        access_key_id: str,
        secret_access_key: str,
        region: str,
        *,
        store_id: str = "s3",
        prefix: str = _DEFAULT_PREFIX,
        client: Any | None = None,
    ) -> None:
        self._config = S3ObjectStoreConfig(
            endpoint, bucket, access_key_id, secret_access_key, region, store_id, prefix
        )
        self._owns_client = client is None
        if client is None:
            import boto3
            from botocore.config import Config

            try:
                client = boto3.client(
                    "s3",
                    endpoint_url=endpoint,
                    aws_access_key_id=access_key_id,
                    aws_secret_access_key=secret_access_key,
                    region_name=region,
                    verify=True,
                    config=Config(
                        connect_timeout=5,
                        read_timeout=30,
                        retries={"total_max_attempts": 1, "mode": "standard"},
                        signature_version="s3v4",
                        s3={"addressing_style": "path"},
                        request_checksum_calculation="when_required",
                        response_checksum_validation="when_required",
                    ),
                )
            except Exception:  # noqa: BLE001 - SDK initialization errors may contain secrets
                raise ObjectStoreError("Object store initialization failed") from None
        self._client = client
        self._verification_lock = RLock()
        self._conditional_writes_verified = False
        self._verification_error: ObjectStoreError | None = None

    def close(self) -> None:
        """Release this adapter's SDK connections; injected clients remain caller-owned."""
        with self._verification_lock:
            if self._owns_client:
                try:
                    self._client.close()
                except Exception:  # noqa: BLE001 - SDK cleanup errors can contain provider details
                    raise ObjectStoreError("Object store close failed") from None

    @property
    def store_id(self) -> str:
        """Return the stable configured backend id, never its credentials."""
        return self._config.store_id

    def key_for(self, tenant_id: str, object_id: str) -> str:
        """Derive a scoped key with the same validation as reads and writes."""
        return _make_key(self._config.prefix, tenant_id, object_id)

    def verify_conditional_writes(self) -> None:
        """Gate original PUTs on an observed 412 and unchanged synthetic bytes.

        May be called at startup; put() calls it automatically. Creates two
        different conditional PUTs to one random key inside this platform prefix,
        reads with a small bound, closes the body and deletes only that probe.
        Verification is serialized and cached per adapter, including failures.
        Unsupported semantics raise ObjectStoreUnsupportedError; I/O and cleanup
        failures raise safe ObjectStoreError. No failure permits an original PUT.
        On failure, owned SDK connections are closed even if probe cleanup fails;
        injected clients remain caller-owned. Retry requires a new adapter.
        """
        with self._verification_lock:
            if self._verification_error is not None:
                raise type(self._verification_error)(
                    str(self._verification_error)
                ) from None
            if self._conditional_writes_verified:
                return
            key = f"{self._config.prefix}/_conditional-write-probe/{uuid4().hex}"
            failure = None
            try:
                self._probe_conditional_writes(key)
            except ObjectStoreUnsupportedError as exc:
                failure = exc
            except (ClientError, ParamValidationError) as exc:
                is_unsupported = isinstance(exc, ParamValidationError) or (
                    exc.response.get("Error", {}).get("Code")
                    in {"NotImplemented", "InvalidRequest", "InvalidArgument"}
                )
                failure = (
                    ObjectStoreUnsupportedError(
                        "Object store does not support required conditional writes"
                    )
                    if is_unsupported
                    else ObjectStoreError("Conditional-write verification failed")
                )
            except Exception:  # noqa: BLE001 - SDK/stream errors may contain secrets
                failure = ObjectStoreError("Conditional-write verification failed")
            finally:
                try:
                    self._client.delete_object(Bucket=self._config.bucket, Key=key)
                except Exception:  # noqa: BLE001 - cleanup must not expose provider details
                    if failure is None:
                        failure = ObjectStoreError(
                            "Conditional-write probe cleanup failed"
                        )
                finally:
                    if failure is not None:
                        self._verification_error = failure
                        try:
                            self.close()
                        except ObjectStoreError:
                            pass  # Preserve the gate failure after attempting SDK cleanup.
            if failure is not None:
                raise failure from None
            self._conditional_writes_verified = True

    def _probe_conditional_writes(self, key: str) -> None:
        """Exercise only a synthetic key; never infer support from metadata."""
        original = b"conditional-write-probe-original"
        replacement = b"conditional-write-probe-replaced"
        parameters = {
            "Bucket": self._config.bucket,
            "Key": key,
            "ContentLength": len(original),
            "ContentType": "application/octet-stream",
            "IfNoneMatch": "*",
        }
        self._client.put_object(**parameters, Body=original)
        is_precondition_failed = False
        try:
            self._client.put_object(**parameters, Body=replacement)
        except ClientError as exc:
            if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") != 412:
                raise
            is_precondition_failed = True
        body = self._client.get_object(Bucket=self._config.bucket, Key=key)["Body"]
        try:
            try:
                content = _read_bounded(body, len(original))
            except ObjectTooLargeError:
                raise ObjectStoreUnsupportedError(
                    "Conditional-write probe bytes were replaced"
                ) from None
        finally:
            body.close()
        if not is_precondition_failed or content != original:
            raise ObjectStoreUnsupportedError(
                "Object store did not preserve conditional-write probe bytes"
            )

    def put(
        self, tenant_id: str, object_id: str, content: bytes, content_type: str
    ) -> StoredObject:
        """Conditionally create; byte-verify a duplicate, including lost-ACK retries.

        See ObjectStore.put for inputs and errors. A conditional conflict reads
        at most len(content)+1 bytes and closes the body before returning.
        The compatibility gate must succeed before sending any original bytes.
        """
        key = _make_key(self._config.prefix, tenant_id, object_id)
        _validate_content(content, content_type)
        self.verify_conditional_writes()
        stored = _reference(self._config.store_id, key, content)
        try:
            self._client.put_object(
                Bucket=self._config.bucket,
                Key=key,
                Body=content,
                ContentLength=len(content),
                ContentType=content_type,
                IfNoneMatch="*",
            )
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") not in {
                "PreconditionFailed",
                "412",
            }:
                raise ObjectStoreError("Object upload failed") from None
        except Exception:  # noqa: BLE001 - provider errors may contain request bodies/keys
            raise ObjectStoreError("Object upload failed") from None
        else:
            return stored

        # A provider's metadata/ETag is not evidence of an identical original.
        try:
            existing = self.read(
                tenant_id,
                object_id,
                max_bytes=len(content),
                expected_sha256=stored.sha256,
            )
        except (ObjectTooLargeError, ObjectIntegrityError):
            raise ObjectConflictError(
                "Object already contains different bytes"
            ) from None
        if existing != content:
            raise ObjectConflictError("Object already contains different bytes")
        return stored

    def read(
        self,
        tenant_id: str,
        object_id: str,
        *,
        max_bytes: int,
        expected_sha256: str,
    ) -> bytes:
        """Read actual bytes with a max_bytes+1 budget, always closing the body.

        Neither ContentLength nor metadata determines success, allocation or
        integrity. The caller supplies the trusted digest from its own record.
        See ObjectStore.read for inputs and safe exception types.
        """
        key = _make_key(self._config.prefix, tenant_id, object_id)
        digest = _validate_read(max_bytes, expected_sha256)
        try:
            response = self._client.get_object(Bucket=self._config.bucket, Key=key)
            body = response["Body"]
        except ClientError as exc:
            if _is_missing(exc):
                raise ObjectNotFoundError("Object does not exist") from None
            raise ObjectStoreError("Object read failed") from None
        except Exception:  # noqa: BLE001 - provider errors may contain request bodies/keys
            raise ObjectStoreError("Object read failed") from None

        try:
            try:
                content = _read_bounded(body, max_bytes)
            finally:
                body.close()
        except ObjectTooLargeError:
            raise
        except (IncompleteReadError, ChecksumError, FlexibleChecksumError):
            raise ObjectIntegrityError(
                "Object stream failed integrity checks"
            ) from None
        except Exception:  # noqa: BLE001 - stream/close errors may contain provider details
            raise ObjectStoreError("Object read failed") from None
        _verify_digest(content, digest)
        return content

    def delete(self, tenant_id: str, object_id: str) -> None:
        """Idempotently delete a generated key in the configured bucket/prefix.

        Provider failures are sanitized; this method cannot delete arbitrary keys.
        """
        key = _make_key(self._config.prefix, tenant_id, object_id)
        try:
            self._client.delete_object(Bucket=self._config.bucket, Key=key)
        except ClientError as exc:
            if not _is_missing(exc):
                raise ObjectStoreError("Object deletion failed") from None
        except Exception:  # noqa: BLE001 - provider errors may contain request bodies/keys
            raise ObjectStoreError("Object deletion failed") from None


class InMemoryObjectStore:
    """Thread-safe reference port for integration and injected-failure tests.

    Uses the same key, immutability, digest and size rules as S3, without I/O.
    Content type is validated but not retained; only original bytes are stored.
    """

    def __init__(
        self, *, store_id: str = "memory", prefix: str = _DEFAULT_PREFIX
    ) -> None:
        _validate_scope(store_id, prefix)
        self._store_id = store_id
        self._prefix = prefix
        self._objects: dict[str, bytes] = {}
        self._lock = RLock()

    @property
    def store_id(self) -> str:
        return self._store_id

    def key_for(self, tenant_id: str, object_id: str) -> str:
        return _make_key(self._prefix, tenant_id, object_id)

    def put(
        self, tenant_id: str, object_id: str, content: bytes, content_type: str
    ) -> StoredObject:
        """Create or verify identical bytes; conflicts never replace existing bytes."""
        key = _make_key(self._prefix, tenant_id, object_id)
        _validate_content(content, content_type)
        with self._lock:
            if key in self._objects and self._objects[key] != content:
                raise ObjectConflictError("Object already contains different bytes")
            self._objects[key] = content
        return _reference(self._store_id, key, content)

    def read(
        self,
        tenant_id: str,
        object_id: str,
        *,
        max_bytes: int,
        expected_sha256: str,
    ) -> bytes:
        """Check actual length and digest; missing/oversized/corrupt reads fail."""
        key = _make_key(self._prefix, tenant_id, object_id)
        digest = _validate_read(max_bytes, expected_sha256)
        with self._lock:
            content = self._objects.get(key)
        if content is None:
            raise ObjectNotFoundError("Object does not exist")
        if len(content) > max_bytes:
            raise ObjectTooLargeError("Object exceeds the read limit")
        _verify_digest(content, digest)
        return content

    def delete(self, tenant_id: str, object_id: str) -> None:
        """Remove a generated scoped key; repeated removal succeeds."""
        key = _make_key(self._prefix, tenant_id, object_id)
        with self._lock:
            self._objects.pop(key, None)


def _validate_scope(store_id: str, prefix: str) -> None:
    if not isinstance(store_id, str) or not store_id.strip():
        raise ValueError("Object store id must be nonempty")
    if (
        not isinstance(prefix, str)
        or len(prefix) > 894  # S3's 1024-byte key limit minus separators/hashes.
        or re.fullmatch(r"[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*", prefix) is None
    ):
        raise ValueError("Object prefix must contain safe relative segments")


def _make_key(prefix: str, tenant_id: str, object_id: str) -> str:
    hashes = []
    for identifier in (tenant_id, object_id):
        if not isinstance(identifier, str) or not identifier.strip():
            raise ValueError("Tenant and object ids must be nonempty strings")
        try:
            hashes.append(hashlib.sha256(identifier.encode("utf-8")).hexdigest())
        except UnicodeError:
            raise ValueError("Tenant and object ids must be valid UTF-8") from None
    return f"{prefix}/{hashes[0]}/{hashes[1]}"


def _validate_content(content: bytes, content_type: str) -> None:
    if not isinstance(content, bytes):
        raise ValueError("Object content must be bytes")  # noqa: TRY004 - port validation uses ValueError
    if (
        not isinstance(content_type, str)
        or not content_type.strip()
        or any(
            ord(character) < 32 or ord(character) > 126 for character in content_type
        )
    ):
        raise ValueError("Object content type must be a nonempty safe HTTP header")


def _reference(store_id: str, key: str, content: bytes) -> StoredObject:
    return StoredObject(
        store_id, key, len(content), hashlib.sha256(content).hexdigest()
    )


def _validate_read(max_bytes: int, expected_sha256: str) -> str:
    if type(max_bytes) is not int or max_bytes < 0:
        raise ValueError("Object read limit must be a nonnegative integer")
    if (
        not isinstance(expected_sha256, str)
        or re.fullmatch(r"[0-9a-fA-F]{64}", expected_sha256) is None
    ):
        raise ValueError("Expected SHA256 must contain 64 hexadecimal characters")
    return expected_sha256.lower()


def _verify_digest(content: bytes, expected_sha256: str) -> None:
    if hashlib.sha256(content).hexdigest() != expected_sha256:
        raise ObjectIntegrityError("Object SHA256 does not match")


def _read_bounded(body: Any, max_bytes: int) -> bytes:
    content = bytearray()
    budget = max_bytes + 1
    while len(content) < budget:
        chunk = body.read(min(_READ_CHUNK_BYTES, budget - len(content)))
        if not isinstance(chunk, bytes):
            raise ObjectStoreError("Object stream returned invalid bytes")
        if not chunk:
            break
        content.extend(chunk)
    if len(content) > max_bytes:
        raise ObjectTooLargeError("Object exceeds the read limit")
    return bytes(content)


def _is_missing(error: ClientError) -> bool:
    return error.response.get("Error", {}).get("Code") in {
        "NoSuchKey",
        "NotFound",
        "404",
    }
