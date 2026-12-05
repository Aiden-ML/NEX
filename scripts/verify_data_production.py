"""Exercise the production data API and worker with disposable live dependencies.

Read the test dependency configuration from stdin. The caller provides an empty
platform PostgreSQL database, unaffiliated Redis, an empty S3 bucket, a live
Data-Juicer gateway and a dedicated native PipesHub test owner. This verifier
creates synthetic source tables and writes test records in each dependency.
Dispose of the database, Redis and bucket after use. Output contains checks,
timings and fixed failure codes. Subprocess logs stay in the test directory.
Pass --capacity-profile for a bounded burst of authorized retrieval calls and
resident-memory measurements for the local API and worker processes.
"""

import argparse
import asyncio
import hashlib
import json
import os
import secrets
import socket
import subprocess
import sys
from collections import Counter
from contextlib import AsyncExitStack, ExitStack
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

import httpx
import psycopg
from acceptance_network import LocalTcpLink
from acceptance_process_memory import resident_memory
from psycopg.conninfo import make_conninfo
from verify_managed_pipeshub import AcceptanceError, _call, require
from verify_postgres_collection import _bootstrap

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.object_storage import S3ObjectStore
from agentic_rag.runtime.auth import HmacBearerAuthenticator

QUERY = "1450.00 net revenue period Q1"
SNAPSHOT = b'"period","net revenue"\n"Q1","1450.00"\n"Q2","418.50"\n'
_RUN_WITH_PARENT_PIPE = """
import os
import runpy
import sys
import threading
from pathlib import Path

def exit_when_parent_closes_pipe():
    sys.stdin.buffer.read(1)
    os._exit(0)

pid_file, module = sys.argv[1:3]
if pid_file:
    Path(pid_file).write_text(str(os.getpid()), encoding='ascii')
threading.Thread(target=exit_when_parent_closes_pipe, daemon=True).start()
sys.argv = sys.argv[2:]
runpy.run_module(module, run_name='__main__', alter_sys=True)
"""


def _environment(config, queue_url, directory, tenant):
    bindings = directory / "owners.json"
    bindings.write_text(
        json.dumps(
            [
                {
                    "tenant_id": tenant,
                    "user_id": "owner",
                    "upstream_user_id": config["upstream_user_id"],
                    "token": config["owner_token"],
                }
            ]
        ),
        encoding="utf-8",
    )
    return {
        **{
            key: value
            for key, value in os.environ.items()
            if not key.startswith("AGENTIC_RAG_")
        },
        "AGENTIC_RAG_ENV": "production",
        "AGENTIC_RAG_REQUIRE_REMOTE_INDEX": "true",
        "AGENTIC_RAG_AUTH_MODE": "bearer",
        "AGENTIC_RAG_AUTH_SECRET": secrets.token_hex(32),
        "AGENTIC_RAG_CORS_ORIGINS": "https://acceptance.invalid",
        "AGENTIC_RAG_DATABASE_URL": config["database_url"],
        "AGENTIC_RAG_QUEUE_URL": queue_url,
        "AGENTIC_RAG_QUEUE_STREAM": f"{tenant}:processing",
        "AGENTIC_RAG_WORKER_HEARTBEAT_FILE": str(directory / "worker.heartbeat"),
        "AGENTIC_RAG_ORIGINAL_S3_ENDPOINT": config["s3_endpoint"],
        "AGENTIC_RAG_ORIGINAL_S3_BUCKET": config["s3_bucket"],
        "AGENTIC_RAG_ORIGINAL_S3_REGION": config["s3_region"],
        "AGENTIC_RAG_ORIGINAL_S3_ACCESS_KEY_ID": config["s3_access_key_id"],
        "AGENTIC_RAG_ORIGINAL_S3_SECRET_ACCESS_KEY": config["s3_secret_access_key"],
        "AGENTIC_RAG_CLEANING_URL": config["cleaning_url"],
        "AGENTIC_RAG_CLEANING_TOKEN": config["cleaning_token"],
        "AGENTIC_RAG_PIPESHUB_PUBLICATION_API_URL": config["api_url"],
        "AGENTIC_RAG_PIPESHUB_PUBLICATION_CONNECTOR_URL": config["connector_url"],
        "AGENTIC_RAG_PIPESHUB_PUBLICATION_BINDINGS_FILE": str(bindings),
        "AGENTIC_RAG_PIPESHUB_PUBLICATION_STORE_ID": "production-verification",
    }


def _source_binding(directory, source, tenant, dsn):
    # This input database is dedicated to the verifier. The collection DSN uses
    # a fresh login that can only SELECT the test relation.
    schema, role = "sample_" + uuid4().hex, "sample_reader_" + uuid4().hex
    password = secrets.token_urlsafe(32)
    with psycopg.connect(dsn, connect_timeout=5) as conn:
        _bootstrap(conn, schema, role, password)
    file = directory / "collection.json"
    file.write_text(
        json.dumps(
            [
                {
                    "tenant_id": tenant,
                    "source_id": source,
                    "kind": "database",
                    "name": "quarterly.csv",
                    "postgres": {
                        "dsn": make_conninfo(dsn, user=role, password=password),
                        "schema": schema,
                        "relation": "Sales Register",
                        "columns": ["period", "net revenue"],
                        "order_by": ["period"],
                    },
                },
            ]
        ),
        encoding="utf-8",
    )
    return str(file)


def _stop(process):
    if not process.stdin.closed:
        process.stdin.close()
    try:
        process.wait(timeout=8)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def _start(stack, directory, environment, name, *command, pid_file=None):
    log = stack.enter_context((directory / f"{name}.log").open("wb"))
    # A Windows venv launcher can outlive or be killed before its Python child.
    # The child records its own PID and exits when the verifier closes the pipe.
    process = subprocess.Popen(
        [
            sys.executable,
            "-u",
            "-c",
            _RUN_WITH_PARENT_PIPE,
            str(pid_file or ""),
            *command,
        ],
        env=environment,
        stdout=log,
        stderr=log,
        stdin=subprocess.PIPE,
    )
    stack.callback(_stop, process)
    return process


async def _wait_api(client, process):
    deadline = monotonic() + 50
    while monotonic() < deadline:
        require(process.poll() is None, "api_process_exited")
        try:
            if (await client.get("/health/ready")).status_code == 200:
                return
        except httpx.TransportError:
            pass
        await asyncio.sleep(0.5)
    raise AcceptanceError("api_readiness_deadline")


async def _wait_job(client, owner, job_id, worker, report):
    deadline = monotonic() + 190
    while monotonic() < deadline:
        require(worker.poll() is None, "worker_process_exited")
        job = await _call(client, "GET", f"/v1/data/jobs/{job_id}", owner, 200, "job")
        report["processing_attempt"] = job["attempt"]
        if job["status"] == "succeeded":
            return
        require(job["status"] != "cancelled", "job_cancelled")
        require(
            job["status"] != "failed" or job["attempt"] < job["max_attempts"],
            "job_attempts_exhausted",
        )
        await asyncio.sleep(1)
    raise AcceptanceError("worker_processing_deadline")


def _check_original(config, tenant, raw_id):
    with ExitStack() as stack:
        store = S3ObjectStore(
            config["s3_endpoint"],
            config["s3_bucket"],
            config["s3_access_key_id"],
            config["s3_secret_access_key"],
            config["s3_region"],
        )
        stack.callback(store.close)
        return (
            store.read(
                tenant,
                raw_id,
                max_bytes=len(SNAPSHOT),
                expected_sha256=hashlib.sha256(SNAPSHOT).hexdigest(),
            )
            == SNAPSHOT
        )


async def _search(client, headers):
    result = await _call(
        client,
        "POST",
        "/v1/capabilities/rag_search/execute",
        headers,
        200,
        "rag_search",
        json={"arguments": {"query": QUERY, "limit": 8}},
    )
    return result["output"]["evidence"]


def _cites_row(evidence, version_id):
    return any(
        item["metadata"].get("document_version_id") == version_id
        and item["metadata"].get("source_locator", {}).get("row") == 2
        and "1450.00" in item["content"]
        for item in evidence
    )


async def _profile_reads(client, owner, reader, version_id, processes):
    """Measure 12 authenticated queries, including citation checks, on three lanes."""
    before = {name: resident_memory(pid) for name, pid in processes.items()}

    async def read_lane(headers):
        records = []
        for _ in range(4):
            start = monotonic()
            citation = False
            error = None
            try:
                citation = _cites_row(await _search(client, headers), version_id)
            except AcceptanceError as failure:
                error = str(failure)
            except httpx.TransportError as failure:
                error = type(failure).__name__
            records.append((monotonic() - start, citation, error))
        return records

    started = monotonic()
    async with asyncio.TaskGroup() as group:
        lanes = [
            group.create_task(read_lane(headers)) for headers in (owner, reader, reader)
        ]
    elapsed = monotonic() - started
    samples = [sample for lane in lanes for sample in lane.result()]
    timings, positive, errors = zip(*samples, strict=True)
    after = {name: resident_memory(pid) for name, pid in processes.items()}
    return {
        "concurrent_lanes": len(lanes),
        "requests": len(samples),
        "expected_citations_returned": sum(positive),
        "request_errors": dict(Counter(error for error in errors if error is not None)),
        "median_latency_ms": round(1000 * median(timings), 1),
        "max_latency_ms": round(1000 * max(timings), 1),
        "elapsed_seconds": round(elapsed, 3),
        "local_process_memory_before_burst": before,
        "local_process_memory_after_burst": after,
    }


async def _exercise(
    client, worker, queue, source, tenant, auth, config, report, capacity_processes
):
    checks = report["checks"]
    owner = {"Authorization": "Bearer " + auth.create_token(Principal(tenant, "owner"))}
    reader = {
        "Authorization": "Bearer " + auth.create_token(Principal(tenant, "reader"))
    }
    collect = f"/v1/data/sources/{source}/collect"
    if queue is not None:
        queue.disconnect()
        require(
            (await client.get("/health/ready")).status_code == 503,
            "queue_cut_not_visible",
        )
    started = monotonic()
    created = await _call(client, "POST", collect, owner, 202, "collect_snapshot")
    version = created["version"]
    job_id, version_id = created["job_id"], version["id"]
    document = f"/v1/data/documents/{version_id}"
    job = f"/v1/data/jobs/{job_id}"
    try:
        if queue is not None:
            delivery = await _call(
                client, "GET", job + "/delivery", owner, 200, "pending_delivery"
            )
            job_state = await _call(client, "GET", job, owner, 200, "queued_job")
            checks["collected_and_durably_queued_during_redis_partition"] = (
                job_state["status"] == "queued"
                and delivery["delivery"]["status"] == "pending"
                and delivery["delivery"]["delivery_attempts"] > 0
            )
            checks["unpublished_snapshot_has_no_evidence"] = not await _search(
                client, owner
            )
        checks[
            "s3_received_exact_read_only_postgres_snapshot"
        ] = await asyncio.to_thread(
            _check_original, config, tenant, version["raw_object_id"]
        )
        if queue is not None:
            queue.reconnect()
            started = monotonic()
        await _wait_job(client, owner, job_id, worker, report)
        time_key = (
            "redis_recovery_to_publication_seconds"
            if queue is not None
            else "collection_to_publication_seconds"
        )
        report[time_key] = round(monotonic() - started, 2)
        delivery = await _call(
            client, "GET", job + "/delivery", owner, 200, "delivered_job"
        )
        delivery_check = (
            "same_worker_automatically_recovers_outbox_delivery"
            if queue is not None
            else "worker_delivers_collected_snapshot"
        )
        checks[delivery_check] = delivery["delivery"]["status"] == "delivered"
        current = await _call(client, "GET", document, owner, 200, "published_document")
        published = await _call(
            client, "GET", document + "/publication", owner, 200, "publication_receipt"
        )
        checks["native_index_and_version_published"] = (
            current["status"] == "published"
            and published["publication"]["status"] == "indexed"
        )
        cleaning = current["cleaning_report"]
        checks["real_data_juicer_preprocessor_recorded"] = all(
            section.get("preprocessors")
            and section["preprocessors"][0].get("upstream_revision")
            for section in cleaning.get("sections", [cleaning])
        )
        checks["rag_search_returns_postgres_row_citation"] = _cites_row(
            await _search(client, owner), version_id
        )
        checks["ungranted_reader_has_no_evidence"] = not await _search(client, reader)
        await _call(
            client,
            "PUT",
            document + "/permissions/reader",
            owner,
            204,
            "grant",
            json={"role": "reader"},
        )
        checks["granted_reader_has_same_row_citation"] = _cites_row(
            await _search(client, reader), version_id
        )
        if capacity_processes is not None:
            profile = report["capacity_profile"] = await _profile_reads(
                client, owner, reader, version_id, capacity_processes
            )
            checks["all_concurrent_queries_return_expected_citation"] = (
                profile["expected_citations_returned"] == profile["requests"]
            )
        await _call(
            client, "DELETE", document + "/permissions/reader", owner, 204, "revoke"
        )
        checks["revocation_removes_evidence"] = not await _search(client, reader)
        repeated = await _call(client, "POST", collect, owner, 202, "repeat_collection")
        checks["duplicate_collection_reuses_version_and_job"] = (
            repeated["version"]["id"],
            repeated["job_id"],
        ) == (version_id, job_id)
        lineage = await _call(
            client, "GET", document + "/lineage", owner, 200, "lineage"
        )
        checks["published_lineage_links_snapshot_and_chunks"] = any(
            event["event_type"] == "processed_and_published"
            and version["raw_object_id"] in event["input_ids"]
            and event["output_ids"]
            for event in lineage
        )
    finally:
        if queue is not None:
            queue.reconnect()
        await _call(client, "DELETE", document, owner, 204, "delete_fixture")
        checks["deletion_hides_evidence_and_preserves_s3_original"] = not await _search(
            client, owner
        ) and await asyncio.to_thread(
            _check_original, config, tenant, version["raw_object_id"]
        )


async def verify(config, report, *, capacity_profile=False):
    """Boot API and worker entry points with identical production settings."""
    tenant = "acceptance-" + uuid4().hex
    queue_url = config["redis_url"]
    queue = None
    async with AsyncExitStack() as links:
        if not capacity_profile:
            queue = LocalTcpLink(queue_url)
            require(
                queue.target.scheme == "redis", "expected_disposable_loopback_redis"
            )
            await links.enter_async_context(queue)
            queue_url = queue.url
        with (
            TemporaryDirectory(prefix="data-production-") as temp,
            ExitStack() as processes,
        ):
            directory = Path(temp)
            environment = _environment(config, queue_url, directory, tenant)
            auth = HmacBearerAuthenticator(environment["AGENTIC_RAG_AUTH_SECRET"])
            owner = {
                "Authorization": "Bearer "
                + auth.create_token(Principal(tenant, "owner"))
            }
            with socket.socket() as port_socket:
                port_socket.bind(("127.0.0.1", 0))
                port = port_socket.getsockname()[1]
            command = ("agentic_rag.api", "--host", "127.0.0.1", "--port", str(port))
            async with httpx.AsyncClient(
                base_url=f"http://127.0.0.1:{port}", timeout=15, trust_env=False
            ) as client:
                bootstrap = _start(
                    processes, directory, environment, "bootstrap", *command
                )
                await _wait_api(client, bootstrap)
                source = await _call(
                    client,
                    "POST",
                    "/v1/data/sources",
                    owner,
                    201,
                    "register_source",
                    json={"name": "Production verifier dataset", "kind": "database"},
                )
                _stop(bootstrap)
                environment[
                    "AGENTIC_RAG_SOURCE_COLLECTION_BINDINGS_FILE"
                ] = await asyncio.to_thread(
                    _source_binding,
                    directory,
                    source["id"],
                    tenant,
                    config["database_url"],
                )
                pid_files = (
                    {name: directory / f"{name}.pid" for name in ("api", "worker")}
                    if capacity_profile
                    else {}
                )
                api = _start(
                    processes,
                    directory,
                    environment,
                    "api",
                    *command,
                    pid_file=pid_files.get("api"),
                )
                await _wait_api(client, api)
                worker = _start(
                    processes,
                    directory,
                    environment,
                    "worker",
                    "agentic_rag.data_platform.worker",
                    pid_file=pid_files.get("worker"),
                )
                heartbeat = Path(environment["AGENTIC_RAG_WORKER_HEARTBEAT_FILE"])
                deadline = monotonic() + 50
                while not heartbeat.exists():
                    require(worker.poll() is None, "worker_startup_failed")
                    require(monotonic() < deadline, "worker_startup_deadline")
                    await asyncio.sleep(0.5)
                await _exercise(
                    client,
                    worker,
                    queue,
                    source["id"],
                    tenant,
                    auth,
                    config,
                    report,
                    {
                        name: int(path.read_text(encoding="ascii"))
                        for name, path in pid_files.items()
                    }
                    if capacity_profile
                    else None,
                )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--capacity-profile", action="store_true")
    args = cli.parse_args()
    report = {"checks": {}}
    try:
        asyncio.run(
            verify(json.load(sys.stdin), report, capacity_profile=args.capacity_profile)
        )
    except Exception as error:  # noqa: BLE001 - fixture credentials and provider logs are private
        report["error"] = (
            str(error) if isinstance(error, AcceptanceError) else type(error).__name__
        )
    report["passed"] = (
        "error" not in report
        and bool(report["checks"])
        and all(report["checks"].values())
    )
    print(json.dumps(report), flush=True)
    sys.exit(0 if report["passed"] else 1)
