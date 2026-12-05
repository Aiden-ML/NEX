"""Verify configured dense retrieval over real loopback HTTP without generation.

Pass a retained benchmark run directory. A disposable local-header-mode API uses
that run's isolated SQLite state and dedicated Qdrant collection. This is not a
production-auth or browser test. The command owns and stops only its child API.
"""

import argparse
import json
import os
import socket
import subprocess
import sys
from pathlib import Path
from time import monotonic, sleep

import httpx

ROOT = Path(__file__).resolve().parents[1]


def run(directory):
    """Check actual HTTP wiring, cross-language evidence and fail-closed ACLs."""
    report = json.loads((directory / "results.json").read_text(encoding="utf-8"))
    collection = report["services"]["collection"]
    if not collection.startswith("nex_business_"):
        raise ValueError("An isolated benchmark collection is required")
    with socket.socket() as port_probe:
        port_probe.bind(("127.0.0.1", 0))
        port = port_probe.getsockname()[1]
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("AGENTIC_RAG_")
    }
    environment.update(
        {
            "PYTHONPATH": str(ROOT / "src"),
            "AGENTIC_RAG_ENV": "development",
            "AGENTIC_RAG_AUTH_MODE": "header",
            "AGENTIC_RAG_DATABASE_PATH": str(directory / "state.db"),
            "AGENTIC_RAG_QDRANT_URL": "http://127.0.0.1:55446",
            "AGENTIC_RAG_QDRANT_COLLECTION": collection,
            "AGENTIC_RAG_EMBEDDING_URL": "http://127.0.0.1:11434/v1",
            "AGENTIC_RAG_EMBEDDING_MODEL": "bge-m3:latest",
            "AGENTIC_RAG_EMBEDDING_DIMENSION": "1024",
            "AGENTIC_RAG_FINROBOT_ENABLED": "false",
        }
    )
    checks = []
    with (directory / "http-api.log").open("w", encoding="utf-8") as output:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "agentic_rag.api",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            cwd=ROOT,
            env=environment,
            stdout=output,
            stderr=output,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        try:
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}", timeout=60
            ) as client:
                deadline = monotonic() + 45
                while monotonic() < deadline:
                    if process.poll() is not None:
                        raise RuntimeError("Isolated API exited during startup")
                    try:
                        response = client.get("/health/ready")
                        if response.status_code == 200:
                            break
                    except httpx.ConnectError:
                        pass
                    sleep(0.2)
                else:
                    raise TimeoutError("Isolated API was not ready")
                checks.append({"name": "ready", "status": response.status_code})
                payload = {
                    "arguments": {"query": "微软2024财年净利润是多少？", "limit": 10}
                }
                anonymous = client.post(
                    "/v1/capabilities/rag_search/execute", json=payload
                )
                if anonymous.status_code != 401:
                    raise AssertionError("Anonymous capability call must fail")
                checks.append({"name": "anonymous", "status": anonymous.status_code})
                tenant = "public-financial-vector-development"
                owner_headers = {"X-Tenant-ID": tenant, "X-User-ID": "analyst"}
                owner = client.post(
                    "/v1/capabilities/rag_search/execute",
                    headers=owner_headers,
                    json=payload,
                )
                owner.raise_for_status()
                result = owner.json()["output"]
                evidence = result["evidence"]
                if result["structured_data"].get("retrieval_method") != "qdrant_dense":
                    raise AssertionError(
                        "Configured API did not select the dense retriever"
                    )
                if not any(
                    "Net income" in item["content"] and "88,136" in item["content"]
                    for item in evidence
                ):
                    raise AssertionError(
                        "Chinese query did not retrieve the actual income row"
                    )
                checks.append(
                    {
                        "name": "chinese_financial_query",
                        "status": owner.status_code,
                        "method": "qdrant_dense",
                        "returned": len(evidence),
                        "matching_ids": [
                            item["id"]
                            for item in evidence
                            if "Net income" in item["content"]
                            and "88,136" in item["content"]
                        ],
                    }
                )
                for name, headers in (
                    ("ungranted", {"X-Tenant-ID": tenant, "X-User-ID": "unauthorized"}),
                    (
                        "foreign_tenant",
                        {"X-Tenant-ID": "another-company", "X-User-ID": "analyst"},
                    ),
                ):
                    response = client.post(
                        "/v1/capabilities/rag_search/execute",
                        headers=headers,
                        json=payload,
                    )
                    response.raise_for_status()
                    if response.json()["output"]["evidence"]:
                        raise AssertionError("Isolated HTTP scope leaked evidence")
                    checks.append(
                        {
                            "name": name,
                            "status": response.status_code,
                            "evidence_count": 0,
                        }
                    )
                income = next(
                    item
                    for item in evidence
                    if "Net income" in item["content"] and "88,136" in item["content"]
                )
                grant_path = f"/v1/data/documents/{income['metadata']['document_version_id']}/permissions/unauthorized"
                member_headers = {"X-Tenant-ID": tenant, "X-User-ID": "unauthorized"}
                grant = client.put(
                    grant_path, headers=owner_headers, json={"role": "reader"}
                )
                if grant.status_code != 204:
                    raise AssertionError("Reader grant failed")
                try:
                    granted = client.post(
                        "/v1/capabilities/rag_search/execute",
                        headers=member_headers,
                        json=payload,
                    )
                    granted.raise_for_status()
                    if not any(
                        item["id"] == income["id"]
                        for item in granted.json()["output"]["evidence"]
                    ):
                        raise AssertionError(
                            "Granted reader cannot retrieve the income evidence"
                        )
                    checks.append(
                        {
                            "name": "grant_immediately_effective",
                            "status": granted.status_code,
                        }
                    )
                finally:
                    revoke = client.delete(grant_path, headers=owner_headers)
                    if revoke.status_code != 204:
                        raise AssertionError("Reader revoke failed")
                revoked = client.post(
                    "/v1/capabilities/rag_search/execute",
                    headers=member_headers,
                    json=payload,
                )
                revoked.raise_for_status()
                if revoked.json()["output"]["evidence"]:
                    raise AssertionError("Revoked reader still sees vector evidence")
                checks.append(
                    {
                        "name": "revoke_immediately_effective",
                        "status": revoked.status_code,
                        "evidence_count": 0,
                    }
                )
        finally:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
    record = {
        "kind": "real_tcp_local_header_mode",
        "checks": checks,
        "generation_calls": 0,
        "paid_calls": 0,
        "production_auth": "NOT_RUN",
        "browser": "NOT_RUN",
        "source_candidate": report["candidate"]["sha256"],
    }
    (directory / "http-results.json").write_text(
        json.dumps(record, indent=2), encoding="utf-8"
    )
    print(json.dumps(record))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    run(parser.parse_args().directory.resolve())
