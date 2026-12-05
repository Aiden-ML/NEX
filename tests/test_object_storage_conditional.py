"""Conditional-write compatibility gates and SDK lifetime behavior."""

import traceback
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

from botocore.exceptions import ParamValidationError, ReadTimeoutError
from test_object_storage import (
    _CONFIG,
    _PROVIDER_SECRET,
    FakeS3Client,
    TrackingBody,
    provider_error,
)

from agentic_rag.data_platform.object_storage import (
    InMemoryObjectStore,
    ObjectStoreError,
    ObjectStoreUnsupportedError,
    S3ObjectStore,
)


class S3ConditionalWriteTests(unittest.TestCase):
    """No original bytes reach a client until the synthetic compatibility gate passes."""

    def setUp(self):
        self.client = FakeS3Client()
        self.store = S3ObjectStore(**_CONFIG, client=self.client)

    def assert_probe_only(self, client):
        self.assertTrue(client.put_calls)
        key = client.put_calls[0]["Key"]
        self.assertTrue(
            key.startswith("agentic-rag/originals/_conditional-write-probe/")
        )
        self.assertTrue(all(request["Key"] == key for request in client.put_calls))
        self.assertEqual(client.delete_calls, [{"Bucket": "originals", "Key": key}])
        self.assertNotIn(("originals", key), client.objects)

    def test_first_put_verifies_before_sending_original_and_caches_success(self):
        events = Mock()
        for operation in ("put_object", "get_object", "delete_object"):
            tracked = Mock(wraps=getattr(self.client, operation))
            setattr(self.client, operation, tracked)
            events.attach_mock(tracked, operation)
        stored = self.store.put("tenant", "object", b"real-original", "text/plain")
        self.assertEqual(
            [call[0] for call in events.mock_calls],
            ["put_object", "put_object", "get_object", "delete_object", "put_object"],
        )
        first, second, original = self.client.put_calls
        self.assertEqual(first["Key"], second["Key"])
        self.assertNotEqual(first["Body"], second["Body"])
        self.assertEqual(original["Key"], stored.key)
        self.assertNotEqual(first["Key"], stored.key)
        self.assertTrue(
            all(call["IfNoneMatch"] == "*" for call in self.client.put_calls)
        )
        self.assertTrue(self.client.bodies[0].closed)
        self.store.verify_conditional_writes()
        self.store.put("tenant", "another", b"second-original", "text/plain")
        self.assertEqual(len(self.client.put_calls), 4)
        self.assertEqual(len(self.client.delete_calls), 1)

    def test_explicit_startup_verification_does_not_write_originals(self):
        self.store.verify_conditional_writes()
        self.store.verify_conditional_writes()
        self.assertEqual(len(self.client.put_calls), 2)
        self.assert_probe_only(self.client)
        self.assertTrue(self.client.bodies[0].closed)

    def test_each_adapter_probes_its_own_random_key(self):
        other = S3ObjectStore(**_CONFIG, client=self.client)
        self.store.verify_conditional_writes()
        other.verify_conditional_writes()
        keys = [request["Key"] for request in self.client.delete_calls]
        self.assertEqual(len(set(keys)), 2)
        self.assertTrue(all(len(key.rsplit("/", 1)[1]) == 32 for key in keys))

    def test_probe_uses_configured_prefix_and_stays_inside_key_length_limit(self):
        for prefix in ("platform_v2/raw-objects", "a" * 894):
            with self.subTest(prefix=prefix):
                store = S3ObjectStore(**_CONFIG, prefix=prefix, client=self.client)
                store.verify_conditional_writes()
                key = self.client.delete_calls[-1]["Key"]
                self.assertTrue(key.startswith(f"{prefix}/_conditional-write-probe/"))
                self.assertLessEqual(len(key.encode()), 1024)

    def test_silently_ignored_condition_is_rejected_and_never_sends_original(self):
        def overwrite(**request):
            self.client.put_calls.append(request)
            self.client.objects[(request["Bucket"], request["Key"])] = request["Body"]
            return {}

        self.client.put_object = overwrite
        with self.assertRaises(ObjectStoreUnsupportedError):
            self.store.put("tenant", "object", b"real-original", "text/plain")
        self.assertEqual(len(self.client.put_calls), 2)
        self.assert_probe_only(self.client)
        self.assertTrue(self.client.bodies[0].closed)
        with self.assertRaises(ObjectStoreUnsupportedError):
            self.store.put("tenant", "object", b"real-original", "text/plain")
        self.assertEqual(len(self.client.put_calls), 2)

    def test_success_response_without_412_is_rejected_even_if_bytes_are_preserved(self):
        def preserve_without_412(**request):
            self.client.put_calls.append(request)
            self.client.objects.setdefault(
                (request["Bucket"], request["Key"]), request["Body"]
            )
            return {}

        self.client.put_object = preserve_without_412
        with self.assertRaises(ObjectStoreUnsupportedError):
            self.store.verify_conditional_writes()
        self.assert_probe_only(self.client)

    def test_412_is_insufficient_when_original_probe_bytes_changed(self):
        conditional_put = self.client.put_object

        def overwrite_then_412(**request):
            identity = (request["Bucket"], request["Key"])
            if identity in self.client.objects:
                self.client.put_calls.append(request)
                self.client.objects[identity] = request["Body"]
                raise provider_error("PreconditionFailed", 412)
            return conditional_put(**request)

        self.client.put_object = overwrite_then_412
        with self.assertRaises(ObjectStoreUnsupportedError):
            self.store.verify_conditional_writes()
        self.assert_probe_only(self.client)
        self.assertTrue(self.client.bodies[0].closed)

    def test_probe_rejects_oversized_short_or_empty_bytes_and_closes_body(self):
        for content in (b"x" * 1000, b"short", b""):
            client = FakeS3Client()
            body = TrackingBody(content, chunk_size=2)
            client.get_object = Mock(return_value={"Body": body})
            store = S3ObjectStore(**_CONFIG, client=client)
            with self.subTest(content_length=len(content)):
                with self.assertRaises(ObjectStoreUnsupportedError):
                    store.put("tenant", "object", b"real-original", "text/plain")
                self.assertLessEqual(body.bytes_read, 33)
                self.assertEqual(body.close_calls, 1)
                self.assert_probe_only(client)

    def test_unsupported_sdk_or_service_conditions_use_distinct_safe_error(self):
        for error in (
            provider_error("NotImplemented", 501),
            provider_error("InvalidRequest", 400),
            ParamValidationError(report=_PROVIDER_SECRET),
        ):
            client = FakeS3Client()
            client.put_object = Mock(side_effect=error)
            store = S3ObjectStore(**_CONFIG, client=client)
            with self.subTest(error=type(error)):
                with self.assertRaises(ObjectStoreUnsupportedError) as caught:
                    store.put("tenant", "object", b"real-original", "text/plain")
                self.assertNotIn(_PROVIDER_SECRET, str(caught.exception))
                self.assertTrue(caught.exception.__suppress_context__)
                client.put_object.assert_called_once()
                self.assertEqual(len(client.delete_calls), 1)

    def test_error_name_alone_without_http_412_cannot_certify_service(self):
        conditional_put = self.client.put_object
        self.client.put_object = Mock(
            side_effect=[{}, provider_error("PreconditionFailed", 400)]
        )
        with self.assertRaises(ObjectStoreError):
            self.store.verify_conditional_writes()
        self.assertFalse(self.store._conditional_writes_verified)
        self.assertEqual(len(self.client.delete_calls), 1)
        self.client.put_object = conditional_put
        with self.assertRaises(ObjectStoreError):
            self.store.put("tenant", "object", b"real-original", "text/plain")
        self.assertFalse(self.client.put_calls)

    def test_network_auth_and_cleanup_failures_remain_unverified_and_close_owned_sdk(
        self,
    ):
        for stage in ("first_put", "second_put", "get", "read", "body_close", "delete"):
            client = FakeS3Client()
            failure = ReadTimeoutError(endpoint_url=_PROVIDER_SECRET)
            body = None
            if stage == "first_put":
                client.put_object = Mock(
                    side_effect=provider_error("AccessDenied", 403)
                )
            elif stage == "second_put":
                client.put_object = Mock(side_effect=[{}, failure])
            elif stage == "get":
                client.get_object = Mock(side_effect=failure)
            elif stage in {"read", "body_close"}:
                body = TrackingBody(
                    b"conditional-write-probe-original",
                    read_error=failure if stage == "read" else None,
                    close_error=failure if stage == "body_close" else None,
                )
                client.get_object = Mock(return_value={"Body": body})
            else:
                client.delete_object = Mock(side_effect=failure)
            with self.subTest(stage=stage), patch("boto3.client", return_value=client):
                store = S3ObjectStore(**_CONFIG)
                with self.assertRaises(ObjectStoreError) as caught:
                    store.put("tenant", "object", b"real-original", "text/plain")
                self.assertNotIsInstance(caught.exception, ObjectStoreUnsupportedError)
                self.assertNotIn(
                    _PROVIDER_SECRET,
                    "".join(traceback.format_exception(caught.exception)),
                )
                self.assertFalse(store._conditional_writes_verified)
                self.assertEqual(client.close_calls, 1)
                if stage == "delete":
                    client.delete_object.assert_called_once()
                else:
                    self.assertEqual(len(client.delete_calls), 1)
                if body is not None:
                    self.assertEqual(body.close_calls, 1)
                with self.assertRaises(ObjectStoreError):
                    store.verify_conditional_writes()
                self.assertEqual(client.close_calls, 1)
                store.close()
                self.assertEqual(client.close_calls, 2)

    def test_unsupported_failure_survives_probe_cleanup_and_sdk_close_failures(self):
        client = Mock()
        client.put_object.side_effect = provider_error("NotImplemented", 501)
        client.delete_object.side_effect = RuntimeError(_PROVIDER_SECRET)
        client.close.side_effect = RuntimeError(_PROVIDER_SECRET)
        with patch("boto3.client", return_value=client):
            store = S3ObjectStore(**_CONFIG)
        with self.assertRaises(ObjectStoreUnsupportedError) as caught:
            store.put("tenant", "object", b"real-original", "text/plain")
        self.assertNotIn(
            _PROVIDER_SECRET, "".join(traceback.format_exception(caught.exception))
        )
        client.put_object.assert_called_once()
        client.delete_object.assert_called_once()
        client.close.assert_called_once()
        self.assertFalse(store._conditional_writes_verified)

    def test_probe_cleanup_failure_alone_forbids_original_put(self):
        self.client.delete_object = Mock(side_effect=RuntimeError(_PROVIDER_SECRET))
        with self.assertRaises(ObjectStoreError):
            self.store.put("tenant", "object", b"real-original", "text/plain")
        self.assertEqual(len(self.client.put_calls), 2)
        self.assertFalse(self.store._conditional_writes_verified)
        self.assertTrue(self.client.bodies[0].closed)

    def test_failed_verification_does_not_close_injected_client(self):
        self.client.put_object = Mock(side_effect=provider_error("NotImplemented", 501))
        with self.assertRaises(ObjectStoreUnsupportedError):
            self.store.verify_conditional_writes()
        self.store.close()
        self.assertEqual(self.client.close_calls, 0)

    def test_owned_close_releases_client_after_successful_gate(self):
        with patch("boto3.client", return_value=self.client):
            store = S3ObjectStore(**_CONFIG)
        store.verify_conditional_writes()
        self.assertEqual(self.client.close_calls, 0)
        store.close()
        self.assertEqual(self.client.close_calls, 1)
        # Existing API permits cleanup I/O followed by another explicit close.
        store.delete("tenant", "object")
        store.close()
        self.assertEqual(self.client.close_calls, 2)
        self.assertEqual(len(self.client.put_calls), 2)

    def test_close_does_not_release_injected_client_after_success(self):
        self.store.verify_conditional_writes()
        self.store.close()
        self.assertEqual(self.client.close_calls, 0)

    def test_owned_close_failure_is_safe(self):
        client = Mock()
        client.close.side_effect = RuntimeError(_PROVIDER_SECRET)
        with patch("boto3.client", return_value=client):
            store = S3ObjectStore(**_CONFIG)
        with self.assertRaises(ObjectStoreError) as caught:
            store.close()
        self.assertNotIn(
            _PROVIDER_SECRET, "".join(traceback.format_exception(caught.exception))
        )
        client.close.assert_called_once()

    def test_invalid_put_input_does_not_start_probe(self):
        for tenant, content, content_type in (
            ("", b"original", "text/plain"),
            ("tenant", "original", "text/plain"),
            ("tenant", b"original", "bad\r\nheader"),
        ):
            with self.subTest(tenant=tenant), self.assertRaises(ValueError):
                self.store.put(tenant, "object", content, content_type)
        self.assertFalse(self.client.put_calls)
        self.assertFalse(self.client.delete_calls)

    def test_reads_and_deletes_do_not_require_write_verification(self):
        reference = InMemoryObjectStore().put(
            "tenant", "object", b"original", "text/plain"
        )
        self.client.objects[("originals", reference.key)] = b"original"
        self.assertEqual(
            self.store.read(
                "tenant", "object", max_bytes=8, expected_sha256=reference.sha256
            ),
            b"original",
        )
        self.store.delete("tenant", "object")
        self.assertFalse(self.client.put_calls)

    def test_concurrent_first_writes_share_one_completed_gate(self):
        def write(index):
            return self.store.put("tenant", str(index), b"original", "text/plain")

        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(write, range(16)))
        self.assertEqual(len(results), 16)
        self.assertEqual(len(self.client.put_calls), 18)
        self.assertEqual(len(self.client.get_calls), 1)
        self.assertEqual(len(self.client.delete_calls), 1)
        self.assertEqual(len(self.client.objects), 16)

    def test_concurrent_failed_gate_never_sends_originals(self):
        self.client.put_object = Mock(side_effect=provider_error("NotImplemented", 501))

        def write(index):
            with self.assertRaises(ObjectStoreUnsupportedError):
                self.store.put("tenant", str(index), b"real-original", "text/plain")

        with ThreadPoolExecutor(max_workers=8) as executor:
            list(executor.map(write, range(16)))
        self.client.put_object.assert_called_once()
        self.assertEqual(len(self.client.delete_calls), 1)
        self.assertFalse(self.client.objects)
