"""Bounded Data-Juicer HTTP preprocessing followed by local quality policy.

This adapter imports no Data-Juicer or model runtime. The configured service
owns the fixed NFKC unicode/whitespace profile. Provider failures abort ingestion;
they never trigger a silent fallback to local-only processing.
"""

import hashlib
import json
import math
import re
from contextlib import closing
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import httpx

from agentic_rag.data_platform.cleaning import (
    CleaningDependencyError,
    CleaningError,
    CleaningFinding,
    CleaningReport,
    CleaningResult,
    PreprocessingProof,
    StandardTextCleaner,
)

if TYPE_CHECKING:
    from agentic_rag.data_platform.processing import TextCleaner

PROFILE = "unicode-whitespace-v1"
OPERATORS = ("fix_unicode_mapper", "whitespace_normalization_mapper")
_FIELDS = {
    "text",
    "engine",
    "engine_version",
    "profile",
    "operators",
    "upstream_revision",
    "input_sha256",
    "output_sha256",
    "input_chars",
    "output_chars",
}


class RemoteCleaningError(CleaningDependencyError):
    """Safe preprocessing failure; stage/code never contain provider content.

    The caller must abort or retry its own task explicitly. No request is retried
    by this adapter. A failed remote response yields no trusted proof.
    """

    def __init__(self, stage: str, code: str) -> None:
        # Only adapter-owned constants may cross the external error boundary.
        if stage not in {"input", "request", "response", "lifecycle"} or code not in {
            "invalid_text",
            "limit_exceeded",
            "transport_failure",
            "http_status",
            "invalid_response",
            "closed",
        }:
            stage, code = "response", "invalid_response"
        self.stage = stage
        self.code = code
        super().__init__(f"remote preprocessing failed ({stage}: {code})")


@dataclass(frozen=True, slots=True)
class RemoteCleaningConfig:
    """Worker-owned endpoint and bounds; full URL must end in /v1/clean.

    HTTP is permitted for explicit internal-network deployment. HTTPS uses TLS
    verification. No credentials in URLs, query, fragment or redirects are
    accepted. Keep this object out of document metadata and user input.
    """

    endpoint: str = field(repr=False)
    token: str = field(repr=False)
    expected_engine_version: str = "1.6.2"
    timeout_seconds: float = 30.0
    max_chars: int = 2_000_000
    max_response_bytes: int = 16 * 1024 * 1024

    def __post_init__(self) -> None:
        try:
            if (
                type(self.endpoint) is not str
                or not self.endpoint
                or any(
                    char.isspace() or ord(char) < 32 or ord(char) == 127
                    for char in self.endpoint
                )
            ):
                raise ValueError
            url = urlsplit(self.endpoint)
            if (
                url.scheme not in {"http", "https"}
                or not url.hostname
                or url.username is not None
                or url.password is not None
                or "?" in self.endpoint
                or "#" in self.endpoint
                or "\\" in self.endpoint
                or "%" in url.netloc
                or not url.path.endswith("/v1/clean")
                or "%" in url.path
            ):
                raise ValueError
            _ = url.port
        except (ValueError, TypeError, AttributeError):
            raise ValueError("invalid remote cleaning endpoint") from None
        if (
            type(self.token) is not str
            or not 1 <= len(self.token) <= 4096
            or any(not 33 <= ord(char) <= 126 for char in self.token)
        ):
            raise ValueError("invalid remote cleaning bearer token")
        if type(self.expected_engine_version) is not str or not re.fullmatch(
            r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}", self.expected_engine_version
        ):
            raise ValueError("invalid remote cleaning engine version")
        if (
            type(self.timeout_seconds) not in (int, float)
            or not math.isfinite(self.timeout_seconds)
            or not 0 < self.timeout_seconds <= 300
        ):
            raise ValueError("remote cleaning timeout must be finite and positive")
        if type(self.max_chars) is not int or not 1 <= self.max_chars <= 2_000_000:
            raise ValueError("invalid remote cleaning character limit")
        if (
            type(self.max_response_bytes) is not int
            or not 1 <= self.max_response_bytes <= 64 * 1024 * 1024
        ):
            raise ValueError("invalid remote cleaning response byte limit")


class DataJuicerTextCleaner:
    """Synchronously preprocess remotely, then apply a local TextCleaner.

    Default local policy is StandardTextCleaner, including PII redaction and
    rejection gates. Injected clients remain caller-owned and must use verified
    TLS and a nonretrying transport; each call overrides redirects and timeout.
    This instance closes only clients it created. Use close() during shutdown.
    """

    def __init__(
        self,
        config: RemoteCleaningConfig,
        *,
        local_cleaner: "TextCleaner | None" = None,
        client: httpx.Client | None = None,
    ) -> None:
        self._config = config
        self._local_cleaner = (
            local_cleaner if local_cleaner is not None else StandardTextCleaner()
        )
        self._owns_client = client is None
        self._client = (
            client
            if client is not None
            else httpx.Client(
                verify=True,
                trust_env=False,
                follow_redirects=False,
                timeout=httpx.Timeout(config.timeout_seconds),
                transport=httpx.HTTPTransport(verify=True, retries=0),
            )
        )
        self._closed = False

    def with_redactions(self, patterns: tuple[tuple[str, str], ...]):
        """Share the verified transport while applying a separate immutable local rule snapshot."""
        return DataJuicerTextCleaner(
            self._config,
            local_cleaner=self._local_cleaner.with_redactions(patterns),
            client=self._client,
        )

    def clean(self, text: str) -> CleaningResult:
        """Return local quality output with proof, or raise safe CleaningError.

        Local quality rejection retains the verified remote proof on its report.
        Remote rejection never exposes response bodies, URLs or credentials.
        """
        if self._closed:
            raise RemoteCleaningError("lifecycle", "closed")
        if type(text) is not str:
            raise RemoteCleaningError("input", "invalid_text")
        if len(text) > self._config.max_chars:
            raise RemoteCleaningError("input", "limit_exceeded")
        try:
            input_hash = _sha256(text)
        except UnicodeError:
            raise RemoteCleaningError("input", "invalid_text") from None
        payload = self._request(text)
        value, proof = self._validate(payload, text, input_hash)
        try:
            result = self._local_cleaner.clean(value)
        except CleaningError as exc:
            report = exc.report or CleaningReport(
                "custom",
                len(value),
                0,
                0,
                (
                    CleaningFinding(
                        "local_rejection",
                        "error",
                        1,
                        "Local cleaning rejected preprocessed text",
                    ),
                ),
            )
            raise CleaningError(
                "local cleaning quality gate rejected preprocessed text",
                report=replace(
                    report,
                    preprocessors=(proof, *report.preprocessors),
                ),
            ) from None
        return replace(
            result,
            report=replace(
                result.report, preprocessors=(proof, *result.report.preprocessors)
            ),
        )

    def close(self) -> None:
        """Idempotently close the owned HTTP pool; do not close injected clients."""
        if not self._closed:
            self._closed = True
            if self._owns_client:
                self._client.close()

    def _request(self, text: str) -> object:
        try:
            # Construct directly so injected client defaults cannot add query
            # parameters, credentials, bodies or alternate authentication.
            request = httpx.Request(
                "POST",
                self._config.endpoint,
                json={"text": text},
                headers={
                    "Authorization": f"Bearer {self._config.token}",
                    "Accept": "application/json",
                    "Accept-Encoding": "identity",
                },
                extensions={
                    "timeout": httpx.Timeout(self._config.timeout_seconds).as_dict()
                },
            )
            with closing(
                self._client.send(
                    request,
                    stream=True,
                    auth=None,
                    follow_redirects=False,
                )
            ) as response:
                if response.status_code != 200:
                    raise RemoteCleaningError("response", "http_status")
                if (
                    response.headers.get("content-type", "")
                    .split(";", 1)[0]
                    .strip()
                    .lower()
                    != "application/json"
                ):
                    raise RemoteCleaningError("response", "invalid_response")
                # Identity encoding keeps wire and decoded byte limits equivalent
                # and prevents decompression amplification before the bound.
                if (
                    response.headers.get("content-encoding", "identity").lower()
                    != "identity"
                ):
                    raise RemoteCleaningError("response", "invalid_response")
                length = response.headers.get("content-length")
                if length is not None:
                    if not re.fullmatch(r"[0-9]{1,12}", length):
                        raise RemoteCleaningError("response", "invalid_response")
                    if int(length) > self._config.max_response_bytes:
                        raise RemoteCleaningError("response", "limit_exceeded")
                body = bytearray()
                for chunk in response.iter_bytes(chunk_size=8192):
                    if len(body) + len(chunk) > self._config.max_response_bytes:
                        raise RemoteCleaningError("response", "limit_exceeded")
                    body.extend(chunk)
                if length is not None and int(length) != len(body):
                    raise RemoteCleaningError("response", "invalid_response")
                return json.loads(
                    body.decode("utf-8"), object_pairs_hook=_unique_object
                )
        except RemoteCleaningError:
            raise
        except (UnicodeError, ValueError, RecursionError):
            raise RemoteCleaningError("response", "invalid_response") from None
        except Exception:  # noqa: BLE001 - transport details can contain private input
            # A custom transport may raise arbitrary errors with secrets in its
            # message. Only the fixed stage/code crosses this trust boundary.
            raise RemoteCleaningError("request", "transport_failure") from None

    def _validate(
        self, payload: object, text: str, input_hash: str
    ) -> tuple[str, PreprocessingProof]:
        try:
            if type(payload) is not dict or set(payload) != _FIELDS:
                raise ValueError
            value = payload["text"]
            if type(value) is not str or len(value) > self._config.max_chars:
                raise ValueError
            for name in ("input_chars", "output_chars"):
                if (
                    type(payload[name]) is not int
                    or not 0 <= payload[name] <= self._config.max_chars
                ):
                    raise ValueError
            for name in ("input_sha256", "output_sha256", "upstream_revision"):
                size = 40 if name == "upstream_revision" else 64
                if type(payload[name]) is not str or not re.fullmatch(
                    rf"[0-9a-f]{{{size}}}", payload[name]
                ):
                    raise ValueError
            if (
                payload["engine"] != "data-juicer"
                or payload["engine_version"] != self._config.expected_engine_version
                or payload["profile"] != PROFILE
                or type(payload["operators"]) is not list
                or payload["operators"] != list(OPERATORS)
                or payload["input_chars"] != len(text)
                or payload["output_chars"] != len(value)
                or payload["input_sha256"] != input_hash
                or payload["output_sha256"] != _sha256(value)
            ):
                raise ValueError
            return value, PreprocessingProof(
                engine="data-juicer",
                engine_version=payload["engine_version"],
                profile=PROFILE,
                operators=OPERATORS,
                upstream_revision=payload["upstream_revision"],
                input_sha256=input_hash,
                output_sha256=payload["output_sha256"],
                input_chars=len(text),
                output_chars=len(value),
            )
        except (ValueError, TypeError, UnicodeError):
            raise RemoteCleaningError("response", "invalid_response") from None


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Reject ambiguous JSON duplicate fields instead of accepting last wins."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result
