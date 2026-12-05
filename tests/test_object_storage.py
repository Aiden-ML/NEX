"""Immutable original-byte contract and SDK behavior without a live S3 server."""

import hashlib
import io
import traceback
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError, fields
from unittest.mock import Mock, patch

from botocore.exceptions import (
    ClientError,
    FlexibleChecksumError,
    ParamValidationError,
    ReadTimeoutError,
)
from botocore.response import StreamingBody
from botocore.stub import Stubber

from agentic_rag.data_platform.object_storage import (
    InMemoryObjectStore,
    ObjectConflictError,
    ObjectIntegrityError,
    ObjectNotFoundError,
    ObjectStore,
    ObjectStoreError,
    ObjectTooLargeError,
    S3ObjectStore,
    S3ObjectStoreConfig,
    StoredObject,
)

_CONFIG = {
    "endpoint": "http://garage.internal:3900",
    "bucket": "originals",
    "access_key_id": "private-access-id",
    "secret_access_key": "private-secret-key",
    "region": "garage",
}
_PROVIDER_SECRET = "private-provider-body/secret-key?token=private-token"


def digest(content):
    return hashlib.sha256(content).hexdigest()


def provider_error(code, status=500):
    return ClientError(
        {
            "Error": {"Code": code, "Message": _PROVIDER_SECRET},
            "ResponseMetadata": {"HTTPStatusCode": status},
        },
        "ObjectOperation",
    )


class TrackingBody(io.BytesIO):
    """Record the read budget and force short reads or stream failures."""

    def __init__(self, content, *, chunk_size=None, read_error=None, close_error=None):
        super().__init__(content)
        self.chunk_size = chunk_size
        self.read_error = read_error
        self.close_error = close_error
        self.requests = []
        self.bytes_read = 0
        self.close_calls = 0

    def read(self, size=-1):
        self.requests.append(size)
        if self.read_error is not None:
            raise self.read_error
        if self.chunk_size is not None:
            size = min(size, self.chunk_size)
        content = super().read(size)
        self.bytes_read += len(content)
        return content

    def close(self):
        self.close_calls += 1
        super().close()
        if self.close_error is not None:
            raise self.close_error


class FakeS3Client:
    """Conditional-write fake with an optional committed PUT whose ACK is lost."""

    def __init__(self):
        self.objects = {}
        self.put_calls = []
        self.get_calls = []
        self.delete_calls = []
        self.bodies = []
        self.lose_ack = False
        self.close_calls = 0

    def close(self):
        self.close_calls += 1

    def put_object(self, **request):
        self.put_calls.append(request)
        if request.get("IfNoneMatch") != "*":
            raise AssertionError("Unconditional PUT is forbidden")
        identity = (request["Bucket"], request["Key"])
        if identity in self.objects:
            raise provider_error("PreconditionFailed", 412)
        self.objects[identity] = request["Body"]
        if self.lose_ack:
            self.lose_ack = False
            raise ReadTimeoutError(endpoint_url=_PROVIDER_SECRET)
        return {}

    def get_object(self, **request):
        self.get_calls.append(request)
        identity = (request["Bucket"], request["Key"])
        if identity not in self.objects:
            raise provider_error("NoSuchKey", 404)
        body = TrackingBody(self.objects[identity])
        self.bodies.append(body)
        return {
            "Body": body,
            "ContentLength": 0,
            "Metadata": {"sha256": "untrusted"},
        }

    def delete_object(self, **request):
        self.delete_calls.append(request)
        self.objects.pop((request["Bucket"], request["Key"]), None)
        return {}


class ObjectStoreContract:
    """Run the same externally observable contract on both adapters."""

    def test_reference_is_frozen_and_contains_only_port_fields(self):
        stored = self.store.put("tenant-a", "object", b"original", "text/plain")
        self.assertEqual(
            [field.name for field in fields(StoredObject)],
            ["store_id", "key", "size_bytes", "sha256"],
        )
        self.assertEqual(stored.size_bytes, 8)
        self.assertEqual(stored.sha256, digest(b"original"))
        self.assertIsInstance(self.store, ObjectStore)
        with self.assertRaises(FrozenInstanceError):
            stored.sha256 = "changed"

    def test_roundtrip_and_identical_retry(self):
        content = b"original\x00\xff"
        first = self.store.put("tenant-a", "object", content, "application/pdf")
        second = self.store.put("tenant-a", "object", content, "text/plain")
        self.assertEqual(first, second)
        self.assertEqual(
            self.store.read(
                "tenant-a",
                "object",
                max_bytes=len(content),
                expected_sha256=first.sha256,
            ),
            content,
        )

    def test_different_bytes_never_replace_existing_content(self):
        stored = self.store.put("tenant-a", "object", b"original", "text/plain")
        for content in (b"replaced", b"tiny", b"longer replacement", b""):
            with self.subTest(content=content), self.assertRaises(ObjectConflictError):
                self.store.put("tenant-a", "object", content, "text/plain")
        self.assertEqual(
            self.store.read(
                "tenant-a", "object", max_bytes=8, expected_sha256=stored.sha256
            ),
            b"original",
        )

    def test_keys_hash_tenant_and_object_ids_and_preserve_scope(self):
        object_id = "../../filename with secrets.pdf"
        first = self.store.put("tenant-a", object_id, b"a", "text/plain")
        second = self.store.put("tenant-b", object_id, b"b", "text/plain")
        self.assertNotEqual(first.key, second.key)
        self.assertEqual(
            first.key,
            f"agentic-rag/originals/{digest(b'tenant-a')}/{digest(object_id.encode())}",
        )
        self.assertNotIn("filename", first.key)
        self.store.delete("tenant-a", object_id)
        self.assertEqual(
            self.store.read(
                "tenant-b", object_id, max_bytes=1, expected_sha256=second.sha256
            ),
            b"b",
        )

    def test_wrong_tenant_cannot_read_or_delete_another_original(self):
        stored = self.store.put("tenant-a", "object", b"a", "text/plain")
        with self.assertRaises(ObjectNotFoundError):
            self.store.read(
                "tenant-b", "object", max_bytes=1, expected_sha256=stored.sha256
            )
        self.store.delete("tenant-b", "object")
        self.assertEqual(
            self.store.read(
                "tenant-a", "object", max_bytes=1, expected_sha256=stored.sha256
            ),
            b"a",
        )

    def test_ambiguous_id_pairs_are_not_concatenated_before_hashing(self):
        first = self.store.put("a/b", "c", b"first", "text/plain")
        second = self.store.put("a", "b/c", b"second", "text/plain")
        self.assertNotEqual(first.key, second.key)

    def test_empty_original_and_zero_byte_read_limit(self):
        stored = self.store.put("tenant-a", "object", b"", "text/plain")
        self.assertEqual(
            self.store.put("tenant-a", "object", b"", "text/plain"), stored
        )
        self.assertEqual(
            self.store.read(
                "tenant-a", "object", max_bytes=0, expected_sha256=stored.sha256
            ),
            b"",
        )
        with self.assertRaises(ObjectConflictError):
            self.store.put("tenant-a", "object", b"different", "text/plain")

    def test_actual_size_and_hash_are_checked(self):
        stored = self.store.put("tenant-a", "object", b"original", "text/plain")
        for limit in (0, 7):
            with self.subTest(limit=limit), self.assertRaises(ObjectTooLargeError):
                self.store.read(
                    "tenant-a", "object", max_bytes=limit, expected_sha256=stored.sha256
                )
        with self.assertRaises(ObjectIntegrityError):
            self.store.read(
                "tenant-a", "object", max_bytes=100, expected_sha256=digest(b"corrupt")
            )
        self.assertEqual(
            self.store.read(
                "tenant-a",
                "object",
                max_bytes=100,
                expected_sha256=stored.sha256.upper(),
            ),
            b"original",
        )

    def test_delete_is_idempotent_and_allows_recreate(self):
        self.store.delete("tenant-a", "missing")
        self.store.put("tenant-a", "object", b"original", "text/plain")
        self.store.delete("tenant-a", "object")
        self.store.delete("tenant-a", "object")
        with self.assertRaises(ObjectNotFoundError):
            self.store.read(
                "tenant-a", "object", max_bytes=100, expected_sha256=digest(b"original")
            )
        self.store.put("tenant-a", "object", b"new", "text/plain")

    def test_invalid_ids_are_rejected_by_every_operation(self):
        for invalid in ("", "  ", None, 123, "\ud800"):
            for tenant_id, object_id in ((invalid, "object"), ("tenant", invalid)):
                with self.subTest(tenant=tenant_id, object=object_id):
                    with self.assertRaises(ValueError):
                        self.store.put(tenant_id, object_id, b"", "text/plain")
                    with self.assertRaises(ValueError):
                        self.store.read(
                            tenant_id,
                            object_id,
                            max_bytes=0,
                            expected_sha256=digest(b""),
                        )
                    with self.assertRaises(ValueError):
                        self.store.delete(tenant_id, object_id)

    def test_invalid_content_and_read_arguments(self):
        for content in ("text", bytearray(b"text"), None):
            with self.subTest(content=content), self.assertRaises(ValueError):
                self.store.put("tenant", "object", content, "text/plain")
        for content_type in ("", None, "text/plain\r\nSecret: value", "中文"):
            with self.subTest(content_type=content_type), self.assertRaises(ValueError):
                self.store.put("tenant", "object", b"", content_type)
        for limit in (-1, True, 1.5, None):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                self.store.read(
                    "tenant", "object", max_bytes=limit, expected_sha256=digest(b"")
                )
        for expected in ("", "g" * 64, "a" * 63, "a" * 65, None):
            with self.subTest(expected=expected), self.assertRaises(ValueError):
                self.store.read(
                    "tenant", "object", max_bytes=0, expected_sha256=expected
                )


class InMemoryObjectStoreTests(ObjectStoreContract, unittest.TestCase):
    def setUp(self):
        self.store = InMemoryObjectStore()

    def test_competing_writes_have_exactly_one_content_winner(self):
        def write(index):
            content = b"first" if index % 2 else b"second"
            try:
                return self.store.put("tenant", "object", content, "text/plain")
            except ObjectConflictError:
                return None

        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(write, range(40)))
        winners = [stored for stored in results if stored is not None]
        self.assertEqual(len(winners), 20)
        self.assertEqual(len(set(winners)), 1)


class S3ObjectStoreTests(ObjectStoreContract, unittest.TestCase):
    def setUp(self):
        self.client = FakeS3Client()
        self.store = S3ObjectStore(**_CONFIG, client=self.client)
        # Exercise the gate, then isolate existing operation-specific assertions.
        self.store.verify_conditional_writes()
        self.client.put_calls.clear()
        self.client.get_calls.clear()
        self.client.delete_calls.clear()
        self.client.bodies.clear()

    def test_lost_ack_is_not_automatically_retried_and_explicit_retry_verifies_bytes(
        self,
    ):
        self.client.lose_ack = True
        with self.assertRaises(ObjectStoreError):
            self.store.put("tenant", "object", b"original", "text/plain")
        self.assertEqual(len(self.client.put_calls), 1)
        self.assertEqual(len(self.client.get_calls), 0)
        stored = self.store.put("tenant", "object", b"original", "text/plain")
        self.assertEqual(stored.sha256, digest(b"original"))
        self.assertEqual(len(self.client.put_calls), 2)
        self.assertEqual(len(self.client.get_calls), 1)
        self.assertTrue(self.client.bodies[-1].closed)

    def test_forged_metadata_cannot_turn_different_content_into_idempotent_success(
        self,
    ):
        stored = self.store.put("tenant", "object", b"original", "text/plain")
        body = TrackingBody(b"replaced")
        self.client.get_object = Mock(
            return_value={
                "Body": body,
                "ContentLength": stored.size_bytes,
                "Metadata": {"sha256": stored.sha256},
                "ETag": stored.sha256,
            }
        )
        with self.assertRaises(ObjectConflictError):
            self.store.put("tenant", "object", b"original", "text/plain")
        self.assertTrue(body.closed)

    def test_read_never_uses_content_length_or_metadata_as_proof(self):
        for content_length in (0, 10**30, None):
            body = TrackingBody(b"original", chunk_size=2)
            self.client.get_object = Mock(
                return_value={
                    "Body": body,
                    "ContentLength": content_length,
                    "Metadata": {"sha256": digest(b"different")},
                }
            )
            with self.subTest(content_length=content_length):
                self.assertEqual(
                    self.store.read(
                        "tenant",
                        "object",
                        max_bytes=8,
                        expected_sha256=digest(b"original"),
                    ),
                    b"original",
                )
                self.assertTrue(body.closed)
                self.assertTrue(all(0 < size <= 9 for size in body.requests))

    def test_oversized_short_reads_stop_at_limit_plus_one_and_close(self):
        body = TrackingBody(b"0123456789" * 100, chunk_size=2)
        self.client.get_object = Mock(return_value={"Body": body, "ContentLength": 1})
        with self.assertRaises(ObjectTooLargeError):
            self.store.read(
                "tenant", "object", max_bytes=7, expected_sha256=digest(b"")
            )
        self.assertEqual(body.bytes_read, 8)
        self.assertEqual(body.requests, [8, 6, 4, 2])
        self.assertEqual(body.close_calls, 1)

    def test_body_closes_on_hash_failure_read_failure_and_close_failure(self):
        for read_error, close_error, expected in (
            (None, None, ObjectIntegrityError),
            (RuntimeError(_PROVIDER_SECRET), None, ObjectStoreError),
            (ReadTimeoutError(endpoint_url=_PROVIDER_SECRET), None, ObjectStoreError),
            (
                FlexibleChecksumError(error_msg=_PROVIDER_SECRET),
                None,
                ObjectIntegrityError,
            ),
            (None, RuntimeError(_PROVIDER_SECRET), ObjectStoreError),
        ):
            body = TrackingBody(b"bad", read_error=read_error, close_error=close_error)
            self.client.get_object = Mock(return_value={"Body": body})
            with self.subTest(
                read_error=type(read_error), close_error=type(close_error)
            ):
                with self.assertRaises(expected) as caught:
                    self.store.read(
                        "tenant",
                        "object",
                        max_bytes=10,
                        expected_sha256=digest(b"good"),
                    )
                self.assertNotIn(_PROVIDER_SECRET, str(caught.exception))
                self.assertTrue(body.closed)
                self.assertEqual(body.close_calls, 1)

    def test_real_streaming_body_is_closed_and_truncated_length_fails_safely(self):
        raw = io.BytesIO(b"original")
        body = StreamingBody(raw, 8)
        self.client.get_object = Mock(return_value={"Body": body})
        self.assertEqual(
            self.store.read(
                "tenant", "object", max_bytes=8, expected_sha256=digest(b"original")
            ),
            b"original",
        )
        self.assertTrue(raw.closed)
        raw = io.BytesIO(b"short")
        self.client.get_object = Mock(return_value={"Body": StreamingBody(raw, 10)})
        with self.assertRaises(ObjectIntegrityError):
            self.store.read(
                "tenant", "object", max_bytes=10, expected_sha256=digest(b"short")
            )
        self.assertTrue(raw.closed)

    def test_stream_chunks_are_bounded_even_for_large_caller_limits(self):
        body = TrackingBody(b"original")
        self.client.get_object = Mock(return_value={"Body": body})
        self.store.read(
            "tenant", "object", max_bytes=10**12, expected_sha256=digest(b"original")
        )
        self.assertLessEqual(max(body.requests), 64 * 1024)
        self.assertTrue(body.closed)

    def test_unsupported_conditional_put_never_falls_back_to_overwrite(self):
        for error in (
            provider_error("NotImplemented", 501),
            provider_error("InvalidRequest", 400),
            ParamValidationError(report=_PROVIDER_SECRET),
            provider_error("ConditionalRequestConflict", 409),
        ):
            client = Mock()
            client.put_object.side_effect = error
            store = S3ObjectStore(**_CONFIG, client=client)
            with self.subTest(error=type(error)), self.assertRaises(ObjectStoreError):
                store.put("tenant", "object", b"original", "text/plain")
            client.put_object.assert_called_once()
            self.assertEqual(client.put_object.call_args.kwargs["IfNoneMatch"], "*")
            client.get_object.assert_not_called()
            client.delete_object.assert_called_once()
            self.assertEqual(
                client.delete_object.call_args.kwargs["Key"],
                client.put_object.call_args.kwargs["Key"],
            )

    def test_numeric_precondition_error_still_verifies_existing_bytes(self):
        self.client.put_object = Mock(side_effect=provider_error("412", 412))
        body = TrackingBody(b"original")
        self.client.get_object = Mock(return_value={"Body": body})
        self.store.put("tenant", "object", b"original", "text/plain")
        self.assertEqual(body.bytes_read, 8)
        self.assertTrue(body.closed)

    def test_delete_tolerates_only_missing_objects_not_missing_buckets(self):
        for code in ("NoSuchKey", "NotFound", "404"):
            self.client.delete_object = Mock(side_effect=provider_error(code, 404))
            self.store.delete("tenant", "object")
        self.client.delete_object = Mock(
            side_effect=provider_error("NoSuchBucket", 404)
        )
        with self.assertRaises(ObjectStoreError):
            self.store.delete("tenant", "object")

    def test_operation_failures_do_not_expose_provider_details_keys_or_credentials(
        self,
    ):
        key = self.store.put("tenant", "object", b"original", "text/plain").key
        for operation, invoke in (
            (
                "put_object",
                lambda: self.store.put("tenant", "object", b"original", "text/plain"),
            ),
            (
                "get_object",
                lambda: self.store.read(
                    "tenant", "object", max_bytes=8, expected_sha256=digest(b"original")
                ),
            ),
            ("delete_object", lambda: self.store.delete("tenant", "object")),
        ):
            for error in (
                provider_error("AccessDenied", 403),
                RuntimeError(f"{key} {_PROVIDER_SECRET}"),
            ):
                with (
                    self.subTest(operation=operation, error=type(error)),
                    patch.object(self.client, operation, side_effect=error),
                    patch("sys.stdout", new_callable=io.StringIO) as stdout,
                    patch("sys.stderr", new_callable=io.StringIO) as stderr,
                ):
                    rendered = self._render_safe_failure(invoke)
                    for secret in (
                        key,
                        _PROVIDER_SECRET,
                        _CONFIG["access_key_id"],
                        _CONFIG["secret_access_key"],
                    ):
                        self.assertNotIn(
                            secret, rendered + stdout.getvalue() + stderr.getvalue()
                        )

    def _render_safe_failure(self, invoke):
        try:
            invoke()
        except ObjectStoreError as safe_error:
            self.assertIsNone(safe_error.__cause__)
            self.assertTrue(safe_error.__suppress_context__)
            return "".join(traceback.format_exception(safe_error))
        self.fail("Expected safe storage failure")


class ObjectStoreConfigurationTests(unittest.TestCase):
    def test_credentials_are_excluded_from_config_and_adapter_repr(self):
        config = S3ObjectStoreConfig(**_CONFIG)
        store = S3ObjectStore(**_CONFIG, client=FakeS3Client())
        for secret in (_CONFIG["access_key_id"], _CONFIG["secret_access_key"]):
            self.assertNotIn(secret, repr(config))
            self.assertNotIn(secret, repr(store))
        with self.assertRaises(FrozenInstanceError):
            config.prefix = "other"

    def test_prefix_validation_is_shared_and_cannot_escape_scope(self):
        for prefix in (
            "",
            "/absolute",
            "../parent",
            "safe/../parent",
            "safe/./key",
            "safe//key",
            "safe/",
            "C:/absolute",
            "safe\\key",
            "%2e%2e",
            "a" * 895,
            None,
        ):
            with self.subTest(prefix=prefix):
                with self.assertRaises(ValueError):
                    S3ObjectStore(**_CONFIG, prefix=prefix, client=FakeS3Client())
                with self.assertRaises(ValueError):
                    InMemoryObjectStore(prefix=prefix)
        store = S3ObjectStore(
            **_CONFIG,
            prefix="platform_v2/raw-objects",
            store_id="garage",
            client=FakeS3Client(),
        )
        stored = store.put("tenant", "object", b"", "text/plain")
        self.assertTrue(stored.key.startswith("platform_v2/raw-objects/"))
        self.assertEqual(stored.store_id, "garage")

    def test_endpoint_must_be_explicit_without_embedded_secrets(self):
        for endpoint in (
            "",
            None,
            123,
            "garage.internal",
            "ftp://garage.internal",
            "http://",
            "http://garage.internal:bad",
            "http://garage.internal:0",
            "http://private-secret-key@garage.internal",
            "http://garage.internal?secret=private-secret-key",
            "http://garage.internal#secret",
            "http://garage. internal",
        ):
            with (
                self.subTest(endpoint=endpoint),
                self.assertRaises(ValueError) as caught,
            ):
                S3ObjectStore(
                    **{**_CONFIG, "endpoint": endpoint}, client=FakeS3Client()
                )
            self.assertNotIn("private-secret-key", str(caught.exception))

    def test_invalid_store_configuration_fails_before_sdk_creation(self):
        for changes in (
            {"store_id": ""},
            {"bucket": "../other"},
            {"bucket": "arn:aws:s3:::other"},
            {"access_key_id": ""},
            {"secret_access_key": ""},
            {"region": ""},
        ):
            with self.subTest(changes=changes), patch("boto3.client") as create:
                with self.assertRaises(ValueError):
                    S3ObjectStore(**{**_CONFIG, **changes})
                create.assert_not_called()

    def test_sdk_configuration_has_verified_tls_timeouts_and_no_retries(self):
        for endpoint in ("http://192.168.1.2:3900", "https://garage.internal"):
            with self.subTest(endpoint=endpoint), patch("boto3.client") as create:
                S3ObjectStore(**{**_CONFIG, "endpoint": endpoint})
                kwargs = create.call_args.kwargs
                self.assertEqual(kwargs["endpoint_url"], endpoint)
                self.assertIs(kwargs["verify"], True)
                self.assertEqual(kwargs["aws_access_key_id"], _CONFIG["access_key_id"])
                self.assertEqual(
                    kwargs["aws_secret_access_key"], _CONFIG["secret_access_key"]
                )
                config = kwargs["config"]
                self.assertEqual(config.connect_timeout, 5)
                self.assertEqual(config.read_timeout, 30)
                self.assertEqual(config.retries["total_max_attempts"], 1)
                self.assertEqual(config.s3["addressing_style"], "path")
                self.assertEqual(config.request_checksum_calculation, "when_required")

    def test_client_initialization_errors_are_sanitized(self):
        with (
            patch("boto3.client", side_effect=RuntimeError(_PROVIDER_SECRET)),
            self.assertRaises(ObjectStoreError) as caught,
        ):
            S3ObjectStore(**_CONFIG)
        self.assertNotIn(_PROVIDER_SECRET, str(caught.exception))
        self.assertTrue(caught.exception.__suppress_context__)


class S3SDKTests(unittest.TestCase):
    """Use the installed SDK models and transport hooks, without network calls."""

    def setUp(self):
        self.store = S3ObjectStore(**_CONFIG)
        self.addCleanup(self.store._client.close)

    def test_stubber_accepts_conditional_put_and_duplicate_verification(self):
        key = (
            InMemoryObjectStore().put("tenant", "object", b"original", "text/plain").key
        )
        put_parameters = {
            "Bucket": "originals",
            "Key": key,
            "Body": b"original",
            "ContentLength": 8,
            "ContentType": "text/plain",
            "IfNoneMatch": "*",
        }
        raw = io.BytesIO(b"original")
        probe_raw = io.BytesIO(b"conditional-write-probe-original")
        probe_key = "agentic-rag/originals/_conditional-write-probe/probe-id"
        probe_parameters = {
            "Bucket": "originals",
            "Key": probe_key,
            "Body": b"conditional-write-probe-original",
            "ContentLength": 32,
            "ContentType": "application/octet-stream",
            "IfNoneMatch": "*",
        }
        with (
            patch(
                "agentic_rag.data_platform.object_storage.uuid4",
                return_value=Mock(hex="probe-id"),
            ),
            Stubber(self.store._client) as stubber,
        ):
            stubber.add_response("put_object", {}, probe_parameters)
            stubber.add_client_error(
                "put_object",
                service_error_code="PreconditionFailed",
                http_status_code=412,
                expected_params={
                    **probe_parameters,
                    "Body": b"conditional-write-probe-replaced",
                },
            )
            stubber.add_response(
                "get_object",
                {"Body": StreamingBody(probe_raw, 32)},
                {"Bucket": "originals", "Key": probe_key},
            )
            stubber.add_response(
                "delete_object", {}, {"Bucket": "originals", "Key": probe_key}
            )
            stubber.add_response("put_object", {}, put_parameters)
            stubber.add_client_error(
                "put_object",
                service_error_code="PreconditionFailed",
                http_status_code=412,
                expected_params=put_parameters,
            )
            stubber.add_response(
                "get_object",
                {
                    "Body": StreamingBody(raw, 8),
                    "ContentLength": 999,
                    "Metadata": {"sha256": "fake"},
                },
                {"Bucket": "originals", "Key": key},
            )
            first = self.store.put("tenant", "object", b"original", "text/plain")
            self.assertEqual(
                first, self.store.put("tenant", "object", b"original", "text/plain")
            )
            stubber.assert_no_pending_responses()
        self.assertTrue(raw.closed)
        self.assertTrue(probe_raw.closed)

    def test_sdk_transport_does_not_retry_a_put_timeout(self):
        # Private fixture certification isolates the real-original transport test.
        # Default instances (including Stubber above) must exercise the gate.
        self.store._conditional_writes_verified = True
        with (
            patch.object(
                self.store._client._endpoint.http_session,
                "send",
                side_effect=ReadTimeoutError(endpoint_url=_PROVIDER_SECRET),
            ) as send,
            self.assertRaises(ObjectStoreError),
        ):
            self.store.put("tenant", "object", b"original", "text/plain")
        self.assertEqual(send.call_count, 1)


if __name__ == "__main__":
    unittest.main()
