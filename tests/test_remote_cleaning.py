"""HTTP contract tests, not evidence of real Data-Juicer operator execution."""

import hashlib
import json
import subprocess
import sys
import unittest
from dataclasses import replace
from unittest.mock import patch

import httpx

from agentic_rag.data_platform.cleaning import (
    CleaningError,
    CleaningPolicy,
    StandardTextCleaner,
)
from agentic_rag.data_platform.remote_cleaning import (
    OPERATORS,
    PROFILE,
    DataJuicerTextCleaner,
    RemoteCleaningConfig,
    RemoteCleaningError,
)

TOKEN = "contract-secret-token"
ENDPOINT = "https://preprocessor.invalid/v1/clean"


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def payload(text, output=None):
    output = text if output is None else output
    return {
        "text": output,
        "engine": "data-juicer",
        "engine_version": "1.6.2",
        "profile": PROFILE,
        "operators": list(OPERATORS),
        "upstream_revision": "a" * 40,
        "input_sha256": digest(text),
        "output_sha256": digest(output),
        "input_chars": len(text),
        "output_chars": len(output),
    }


class TrackedStream(httpx.SyncByteStream):
    """Track bounded reads and closure without allocating a large body."""

    def __init__(self, chunks):
        self.chunks = chunks
        self.read_count = 0
        self.closed = False

    def __iter__(self):
        for chunk in self.chunks:
            self.read_count += 1
            yield chunk

    def close(self):
        self.closed = True


class RemoteCleaningTests(unittest.TestCase):
    def test_additive_policy_snapshot_retains_remote_proof_without_mutating_or_closing_base(
        self,
    ):
        source = "Financial context. " * 30 + "SYNTHETIC123456789"
        cleaner = self.cleaner(
            lambda request: httpx.Response(200, json=payload(source))
        )
        scoped = cleaner.with_redactions((("synthetic_only", r"SYNTHETIC\d+"),))
        result = scoped.clean(source)
        self.assertNotIn("SYNTHETIC123456789", result.text)
        self.assertEqual(digest(source), result.report.preprocessors[0].input_sha256)
        scoped.close()
        self.assertIn("SYNTHETIC123456789", cleaner.clean(source).text)

    def config(self, **changes):
        return replace(RemoteCleaningConfig(ENDPOINT, TOKEN), **changes)

    def cleaner(self, handler, *, config=None, local_cleaner=None, **client_kwargs):
        client = httpx.Client(transport=httpx.MockTransport(handler), **client_kwargs)
        self.addCleanup(client.close)
        cleaner = DataJuicerTextCleaner(
            config or self.config(),
            local_cleaner=local_cleaner,
            client=client,
        )
        self.addCleanup(cleaner.close)
        return cleaner

    def test_post_contract_and_local_pii_then_audit_proof(self):
        source = "Ａ公司　收入增长，联系 alice@example.com，" + "财务业务背景" * 20
        output = source.replace("Ａ", "A").replace("　", " ")
        calls = []

        def handler(request):
            calls.append(request)
            self.assertEqual(request.method, "POST")
            self.assertEqual(str(request.url), ENDPOINT)
            self.assertEqual(json.loads(request.content), {"text": source})
            self.assertEqual(request.headers["Authorization"], f"Bearer {TOKEN}")
            self.assertEqual(request.headers["Accept-Encoding"], "identity")
            self.assertEqual(set(request.extensions["timeout"].values()), {30.0})
            return httpx.Response(200, json=payload(source, output))

        cleaner = self.cleaner(handler)
        result = cleaner.clean(source)
        self.assertEqual(len(calls), 1)
        self.assertIn("[REDACTED_EMAIL]", result.text)
        self.assertNotIn("alice", result.text)
        self.assertEqual(result.report.input_chars, len(output))
        proof = result.report.preprocessors[0]
        self.assertEqual(proof.input_chars, len(source))
        self.assertEqual(proof.output_sha256, digest(output))
        self.assertEqual(proof.operators, OPERATORS)
        report = result.report.as_dict()
        self.assertEqual(
            report["preprocessors"][0],
            {
                key: value
                for key, value in payload(source, output).items()
                if key != "text"
            },
        )
        serialized = json.dumps(report)
        for secret in (TOKEN, ENDPOINT, "alice", source, output):
            self.assertNotIn(secret, serialized)

    def test_local_quality_rejection_retains_verified_proof(self):
        text = "alice@example.com"
        cleaner = self.cleaner(lambda _: httpx.Response(200, json=payload(text)))
        with self.assertRaises(CleaningError) as failure:
            cleaner.clean(text)
        report = failure.exception.report
        self.assertEqual(report.status, "rejected")
        self.assertEqual(report.preprocessors[0].input_sha256, digest(text))
        self.assertNotIn(text, json.dumps(report.as_dict()))

    def test_custom_reportless_local_rejection_also_keeps_proof(self):
        class Rejector:
            def clean(self, text):
                raise CleaningError("unsafe source content")

        cleaner = self.cleaner(
            lambda _: httpx.Response(200, json=payload("abc")), local_cleaner=Rejector()
        )
        with self.assertRaises(CleaningError) as failure:
            cleaner.clean("abc")
        self.assertEqual(failure.exception.report.status, "rejected")
        self.assertEqual(len(failure.exception.report.preprocessors), 1)
        self.assertNotIn("unsafe", str(failure.exception))

    def test_local_policy_is_preserved(self):
        text = "row\nrow\nnew"
        cleaner = self.cleaner(
            lambda _: httpx.Response(200, json=payload(text)),
            local_cleaner=StandardTextCleaner(CleaningPolicy(deduplicate_lines=True)),
        )
        result = cleaner.clean(text)
        self.assertEqual(result.text, "row\nnew")
        self.assertEqual(result.report.duplicate_lines, 1)

    def test_provider_failure_is_safe_and_never_retries_or_falls_back(self):
        for error in (httpx.ReadTimeout(TOKEN + ENDPOINT), RuntimeError(TOKEN)):
            with self.subTest(error=type(error).__name__):
                calls = []

                def handler(request, calls=calls, error=error):
                    calls.append(request)
                    raise error

                cleaner = self.cleaner(handler)
                with self.assertRaises(RemoteCleaningError) as failure:
                    cleaner.clean("abc")
                self.assertEqual(len(calls), 1)
                self.assertEqual(failure.exception.stage, "request")
                self.assertIsNone(failure.exception.report)
                self.assertNotIn(TOKEN, str(failure.exception))
                self.assertNotIn(ENDPOINT, str(failure.exception))
                self.assertTrue(failure.exception.__suppress_context__)

    def test_http_errors_and_redirects_close_without_reading_bodies(self):
        for status in (201, 204, 301, 302, 307, 308, 400, 401, 429, 500, 503):
            with self.subTest(status=status):
                stream = TrackedStream([TOKEN.encode()])
                calls = []

                def handler(request, calls=calls, status=status, stream=stream):
                    calls.append(request)
                    return httpx.Response(
                        status,
                        stream=stream,
                        headers={"Location": "https://evil.invalid"},
                    )

                cleaner = self.cleaner(handler, follow_redirects=True)
                with self.assertRaises(RemoteCleaningError) as failure:
                    cleaner.clean("abc")
                self.assertEqual(failure.exception.code, "http_status")
                self.assertEqual(len(calls), 1)
                self.assertEqual(stream.read_count, 0)
                self.assertTrue(stream.closed)

    def test_injected_defaults_cannot_add_query_or_replace_auth(self):
        def handler(request):
            self.assertEqual(str(request.url), ENDPOINT)
            self.assertEqual(request.headers["Authorization"], f"Bearer {TOKEN}")
            self.assertNotIn("x-extra", request.headers)
            return httpx.Response(200, json=payload("abc"))

        self.cleaner(
            handler,
            params={"token": "forbidden"},
            auth=("user", "password"),
            headers={"x-extra": "default"},
        ).clean("abc")

    def test_response_exact_shape_and_every_binding(self):
        good = payload("abc")
        invalid = [[], None, {}, {**good, "arbitrary": TOKEN}]
        invalid.extend(
            {key: value for key, value in good.items() if key != missing}
            for missing in good
        )
        changes = {
            "text": (None, 123, "abcd", "\ud800"),
            "engine": (None, "other"),
            "engine_version": (None, "1.6.1"),
            "profile": (None, "arbitrary-ops"),
            "operators": (
                None,
                "fix_unicode_mapper",
                list(reversed(OPERATORS)),
                [*OPERATORS, "model_op"],
            ),
            "upstream_revision": (None, 0, "a" * 39, "x" * 40, "a" * 41),
            "input_sha256": (None, "b" * 64, "a" * 63, "A" * 64),
            "output_sha256": (None, "b" * 64),
            "input_chars": (None, True, 3.0, -1, 4),
            "output_chars": (None, True, 3.0, -1, 4),
        }
        invalid.extend(
            {**good, key: value} for key, values in changes.items() for value in values
        )
        for index, body in enumerate(invalid):
            with self.subTest(index=index):
                encoded = json.dumps(body).encode()
                cleaner = self.cleaner(
                    lambda _, encoded=encoded: httpx.Response(
                        200,
                        content=encoded,
                        headers={"Content-Type": "application/json"},
                    )
                )
                with self.assertRaises(RemoteCleaningError):
                    cleaner.clean("abc")

    def test_expected_version_is_configurable_and_strict(self):
        body = {**payload("abc"), "engine_version": "1.6.3"}
        result = self.cleaner(
            lambda _: httpx.Response(200, json=body),
            config=self.config(expected_engine_version="1.6.3"),
        ).clean("abc")
        self.assertEqual(result.report.preprocessors[0].engine_version, "1.6.3")

    def test_json_duplicates_encoding_trailing_and_depth_are_rejected(self):
        valid = json.dumps(payload("abc")).encode()
        for body in (
            b"\xff",
            b"not json",
            valid + b" null",
            b'{"text":"one","text":"two"}',
            b"[" * 1500 + b"]" * 1500,
        ):
            with self.subTest(size=len(body)):
                stream = TrackedStream([body])
                cleaner = self.cleaner(
                    lambda _, stream=stream: httpx.Response(
                        200, stream=stream, headers={"Content-Type": "application/json"}
                    )
                )
                with self.assertRaises(RemoteCleaningError):
                    cleaner.clean("abc")
                self.assertTrue(stream.closed)

    def test_stream_limit_is_enforced_without_content_length(self):
        stream = TrackedStream([b"x" * 8192] * 10)
        cleaner = self.cleaner(
            lambda _: httpx.Response(
                200, stream=stream, headers={"Content-Type": "application/json"}
            ),
            config=self.config(max_response_bytes=8192),
        )
        with self.assertRaises(RemoteCleaningError) as failure:
            cleaner.clean("abc")
        self.assertEqual(failure.exception.code, "limit_exceeded")
        self.assertEqual(stream.read_count, 2)
        self.assertTrue(stream.closed)

    def test_response_headers_reject_before_read(self):
        for headers in (
            {},
            {"Content-Type": "text/plain"},
            {"Content-Type": "application/json", "Content-Encoding": "gzip"},
            {"Content-Type": "application/json", "Content-Length": "999999999"},
            {"Content-Type": "application/json", "Content-Length": "nonsense"},
        ):
            with self.subTest(headers=headers):
                stream = TrackedStream([b"secret"])
                cleaner = self.cleaner(
                    lambda _, stream=stream, headers=headers: httpx.Response(
                        200, stream=stream, headers=headers
                    )
                )
                with self.assertRaises(RemoteCleaningError):
                    cleaner.clean("abc")
                self.assertEqual(stream.read_count, 0)
                self.assertTrue(stream.closed)

    def test_misreported_content_length_is_rejected(self):
        cleaner = self.cleaner(
            lambda _: httpx.Response(
                200,
                stream=TrackedStream([json.dumps(payload("abc")).encode()]),
                headers={"Content-Type": "application/json", "Content-Length": "1"},
            )
        )
        with self.assertRaises(RemoteCleaningError):
            cleaner.clean("abc")

    def test_input_limit_invalid_unicode_and_type_avoid_network(self):
        def handler(_):
            self.fail("must not call network")

        cleaner = self.cleaner(handler, config=self.config(max_chars=3))
        for text in ("abcd", "\ud800", b"abc", None, 1):
            with self.subTest(kind=type(text).__name__):
                with self.assertRaises(RemoteCleaningError) as failure:
                    cleaner.clean(text)
                self.assertEqual(failure.exception.stage, "input")

    def test_output_limit_is_independent_of_valid_hash(self):
        cleaner = self.cleaner(
            lambda _: httpx.Response(200, json=payload("abc", "abcd")),
            config=self.config(max_chars=3),
        )
        with self.assertRaises(RemoteCleaningError):
            cleaner.clean("abc")

    def test_exact_character_and_response_byte_limits_pass(self):
        body = json.dumps(payload("中😀文")).encode()
        result = self.cleaner(
            lambda _: httpx.Response(
                200,
                content=body,
                headers={"Content-Type": "application/json; charset=utf-8"},
            ),
            config=self.config(max_chars=3, max_response_bytes=len(body)),
        ).clean("中😀文")
        self.assertEqual(result.report.preprocessors[0].input_chars, 3)

    def test_empty_remote_output_reaches_local_rejection_with_proof(self):
        cleaner = self.cleaner(lambda _: httpx.Response(200, json=payload("abc", "")))
        with self.assertRaises(CleaningError) as failure:
            cleaner.clean("abc")
        self.assertEqual(failure.exception.report.preprocessors[0].output_chars, 0)

    def test_owned_client_tls_no_retry_and_idempotent_close(self):
        with (
            patch(
                "agentic_rag.data_platform.remote_cleaning.httpx.Client"
            ) as constructor,
            patch(
                "agentic_rag.data_platform.remote_cleaning.httpx.HTTPTransport"
            ) as transport,
        ):
            cleaner = DataJuicerTextCleaner(self.config())
            transport.assert_called_once_with(verify=True, retries=0)
            self.assertTrue(constructor.call_args.kwargs["verify"])
            self.assertFalse(constructor.call_args.kwargs["trust_env"])
            self.assertFalse(constructor.call_args.kwargs["follow_redirects"])
            cleaner.close()
            cleaner.close()
            constructor.return_value.close.assert_called_once()
            with self.assertRaises(RemoteCleaningError):
                cleaner.clean("abc")

    def test_injected_client_remains_caller_owned(self):
        client = httpx.Client(
            transport=httpx.MockTransport(lambda _: httpx.Response(200))
        )
        self.addCleanup(client.close)
        cleaner = DataJuicerTextCleaner(self.config(), client=client)
        cleaner.close()
        self.assertFalse(client.is_closed)

    def test_secret_repr_and_config_error_messages(self):
        self.assertNotIn(TOKEN, repr(self.config()))
        self.assertNotIn(ENDPOINT, repr(self.config()))
        invalid_urls = (
            "ftp://host/v1/clean",
            "https:///v1/clean",
            "https://user:secret@host/v1/clean",
            "https://host/v1/clean?token=" + TOKEN,
            "https://host/v1/clean?",
            "https://host/v1/clean#",
            "https://host:99999/v1/clean",
            "https://host/other",
            "https://host/v1/clean\n",
            "https://host\\evil/v1/clean",
            "https://%61host/v1/clean",
            "https://host/%76%31/clean",
            None,
        )
        for endpoint in invalid_urls:
            with self.subTest(endpoint=endpoint):
                with self.assertRaises(ValueError) as failure:
                    self.config(endpoint=endpoint)
                self.assertNotIn(TOKEN, str(failure.exception))
        for token in ("", "abc def", "line\nbreak", "é", None, "a" * 4097):
            with (
                self.subTest(token_type=type(token).__name__),
                self.assertRaises(ValueError),
            ):
                self.config(token=token)

    def test_config_bounds_and_internal_http(self):
        self.assertEqual(
            self.config(endpoint="http://127.0.0.1:9999/v1/clean").token, TOKEN
        )
        for name, values in {
            "timeout_seconds": (None, True, float("nan"), float("inf"), 0, -1, 301),
            "max_chars": (None, True, 1.0, 0, 2_000_001),
            "max_response_bytes": (None, True, 1.0, 0, 64 * 1024 * 1024 + 1),
            "expected_engine_version": (None, "", "v1.6.2", "1.6.2\n"),
        }.items():
            for value in values:
                with (
                    self.subTest(name=name, value=value),
                    self.assertRaises(ValueError),
                ):
                    self.config(**{name: value})

    def test_fresh_backend_import_does_not_import_model_or_data_juicer(self):
        code = """
import sys
from agentic_rag.data_platform.remote_cleaning import DataJuicerTextCleaner
assert not any(name.split('.')[0] in {'data_juicer', 'torch', 'transformers'} for name in sys.modules)
"""
        result = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, check=False
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
