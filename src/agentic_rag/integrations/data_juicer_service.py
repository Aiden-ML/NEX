"""Dedicated authenticated text gateway over actual pinned Data-Juicer operators.

Run in a separate environment with the upstream checkout on PYTHONPATH and its
CPU dependencies installed. Backend API/Workers only call this service over
HTTP. No copied operator implementation, arbitrary recipes, file paths, model
loading, subprocesses or outbound requests are accepted by this gateway.
"""

import hashlib
import hmac
import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

REVISION = "2ee5b0f6b71105ffa4fe19c8604fae254cc4d44f"
ENGINE_VERSION = "1.6.2"
PROFILE = "unicode-whitespace-v1"
OPERATORS = ("fix_unicode_mapper", "whitespace_normalization_mapper")
MAX_CHARS = 2_000_000
MAX_BODY = 16 * 1024 * 1024
_MODEL_PACKAGES = frozenset(
    {
        "torch",
        "tensorflow",
        "transformers",
        "vllm",
        "diffusers",
        "onnxruntime",
        "cv2",
        "av",
    }
)
_GUARD_INSTALLED = False


def install_runtime_guard() -> None:
    """Disable upstream lazy installers, model imports and service egress process-wide.

    Intended only for this dedicated gateway process. Socket bind/listen/accept
    remain available for the HTTP server. It must not be embedded in the API
    process, which needs outbound model/storage access.
    """
    global _GUARD_INSTALLED
    if _GUARD_INSTALLED:
        return
    if any(name in sys.modules for name in _MODEL_PACKAGES):
        raise RuntimeError("Data-Juicer service must start without model runtimes")

    def guard(event, arguments):
        if event in {"subprocess.Popen", "socket.connect", "os.system"}:
            raise RuntimeError("Data-Juicer service external execution is disabled")
        if event == "import" and arguments[0].split(".")[0] in _MODEL_PACKAGES:
            raise ImportError("Data-Juicer service model imports are disabled")

    os.environ.update(
        USE_TORCH="0",
        USE_TF="0",
        USE_JAX="0",
        RAY_JOB="0",
        HF_HUB_OFFLINE="1",
        HF_DATASETS_OFFLINE="1",
    )
    sys.addaudithook(guard)
    _GUARD_INSTALLED = True


class DataJuicerEngine:
    """Own exactly two CPU operators; serialize each bounded in-memory batch.

    The checkout must be the pinned clean upstream revision. Missing packages
    cause startup failure rather than automatic installation. Ray is imported
    by upstream wrappers, but no Ray cluster/actors or model weights are started.
    """

    def __init__(self, source_root: Path) -> None:
        source_root = source_root.resolve(strict=True)
        if not (source_root / "data_juicer/__init__.py").is_file():
            raise ValueError("Data-Juicer source checkout is required")
        for command in (
            ("rev-parse", "HEAD"),
            ("status", "--porcelain", "--untracked-files=no"),
        ):
            result = subprocess.run(
                ["git", "-C", str(source_root), *command],
                capture_output=True,
                text=True,
                check=True,
                timeout=10,
            )
            if (command[0] == "rev-parse" and result.stdout.strip() != REVISION) or (
                command[0] == "status" and result.stdout.strip()
            ):
                raise ValueError(
                    "Data-Juicer checkout revision must match the clean pinned source"
                )
        sys.path.insert(0, str(source_root))
        install_runtime_guard()
        import data_juicer
        from data_juicer.ops.mapper.fix_unicode_mapper import FixUnicodeMapper
        from data_juicer.ops.mapper.whitespace_normalization_mapper import (
            WhitespaceNormalizationMapper,
        )

        if (
            Path(data_juicer.__file__).resolve()
            != source_root / "data_juicer/__init__.py"
            or data_juicer.__version__ != ENGINE_VERSION
        ):
            raise RuntimeError("Unexpected Data-Juicer package identity")
        options = {
            "accelerator": "cpu",
            "num_proc": 1,
            "auto_op_parallelism": False,
            "skip_op_error": False,
        }
        self._operators = (
            FixUnicodeMapper(normalization="NFKC", **options),
            WhitespaceNormalizationMapper(**options),
        )
        self._lock = threading.Lock()

    def clean(self, text: str) -> dict:
        """Execute the real operator process methods; never execute a recipe/run()."""
        if type(text) is not str or len(text) > MAX_CHARS:
            raise ValueError("Invalid cleaning input")
        with self._lock:
            samples = {"text": [text]}
            for operator in self._operators:
                samples = operator.process(samples)
            if (
                set(samples) != {"text"}
                or type(samples["text"]) is not list
                or len(samples["text"]) != 1
            ):
                raise ValueError("Unexpected operator batch result")
            value = samples["text"][0]
            if type(value) is not str or len(value) > MAX_CHARS:
                raise ValueError("Unexpected operator output size")
        return {
            "text": value,
            "engine": "data-juicer",
            "engine_version": ENGINE_VERSION,
            "profile": PROFILE,
            "operators": list(OPERATORS),
            "upstream_revision": REVISION,
            "input_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "output_sha256": hashlib.sha256(value.encode("utf-8")).hexdigest(),
            "input_chars": len(text),
            "output_chars": len(value),
        }


def create_juicer_app() -> FastAPI:
    """Build the dedicated service from operator-owned environment configuration.

    Requires AGENTIC_RAG_DJ_SOURCE_ROOT and AGENTIC_RAG_DJ_SERVICE_TOKEN. Secrets
    and document bodies never enter application errors. Deploy behind TLS when
    crossing untrusted networks. Limit server concurrency to one in the runner.
    """
    token = os.getenv("AGENTIC_RAG_DJ_SERVICE_TOKEN", "")
    if not re.fullmatch(r"[!-~]{32,4096}", token):
        raise ValueError("Data-Juicer service requires a deployment bearer token")
    source = os.getenv("AGENTIC_RAG_DJ_SOURCE_ROOT", "")
    if not source:
        raise ValueError("Data-Juicer source checkout must be configured")
    engine = DataJuicerEngine(Path(source))
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health/ready")
    def ready():
        return {
            "ready": True,
            "engine": "data-juicer",
            "version": ENGINE_VERSION,
            "profile": PROFILE,
            "model_modules_loaded": sum(
                name in sys.modules for name in _MODEL_PACKAGES
            ),
            "ray_cluster_started": sys.modules["ray"].is_initialized(),
        }

    @app.post("/v1/clean")
    async def clean(request: Request):
        supplied = request.headers.get("authorization", "")
        if not hmac.compare_digest(
            supplied.encode("utf-8"), ("Bearer " + token).encode("utf-8")
        ):
            return JSONResponse({"error": "Authentication required"}, status_code=401)
        if (
            request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            != "application/json"
            or request.headers.get("content-encoding", "identity") != "identity"
        ):
            return JSONResponse({"error": "Invalid request format"}, status_code=415)
        body = bytearray()
        async for block in request.stream():
            if len(body) + len(block) > MAX_BODY:
                return JSONResponse(
                    {"error": "Input exceeds the byte limit"}, status_code=413
                )
            body.extend(block)
        try:
            payload = json.loads(body.decode("utf-8"), object_pairs_hook=_unique_object)
            if (
                type(payload) is not dict
                or set(payload) != {"text"}
                or type(payload["text"]) is not str
            ):
                raise ValueError
            if len(payload["text"]) > MAX_CHARS:
                return JSONResponse(
                    {"error": "Input exceeds the character limit"}, status_code=413
                )
            return await run_in_threadpool(engine.clean, payload["text"])
        except Exception:  # noqa: BLE001 - upstream may include input text in exceptions
            return JSONResponse(
                {"error": "Cleaning could not be completed"}, status_code=422
            )

    return app


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field")
        result[key] = value
    return result
