"""Verify real retrieval and financial tools in one authenticated Agent request.

Use the normal AGENTIC_RAG_* deployment environment for model, PipesHub user
bindings, China data and execution limits. Read a JSON verification request on
stdin: tenant_id, user_id, message, expected_text, expected_record_id and
financial_input (the required financial_analysis arguments). Supply an existing
private indexed record and real data APIs. This consumes model quota. Output
contains only checks and execution observations, never credentials or passages.
It covers ASGI API execution, not deployed network or independent content audit.
"""

import asyncio
import json
import re
import sys
from uuid import uuid4

import httpx

from agentic_rag.api.app import create_app
from agentic_rag.contracts import Principal
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import build_business_runtime
from agentic_rag.runtime.config import AppSettings


async def verify(config: dict) -> dict:
    """Exercise the deployment composition root; use no substitute registrations."""

    if not config.get("expected_text") or not config.get("financial_input"):
        raise ValueError(
            "A private positive control and required finance inputs are required"
        )
    runtime = build_business_runtime()
    secret = uuid4().hex
    principal = Principal(config["tenant_id"], config["user_id"])
    app = create_app(
        AppSettings(database_path=":memory:", auth_mode="bearer", auth_secret=secret),
        business_runtime=runtime,
    )
    headers = {
        "Authorization": "Bearer "
        + HmacBearerAuthenticator(secret).create_token(principal)
    }
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://acceptance"
        ) as client,
    ):
        catalog = await client.get("/v1/capabilities", headers=headers)
        catalog.raise_for_status()
        names = {item["name"] for item in catalog.json()}
        response = await client.post(
            "/v1/agent/chat", headers=headers, json={"message": config["message"]}
        )
        if response.status_code != 200:
            return {"passed": False, "http_status": response.status_code}
        execution = response.json()
        result = execution["response"]
        traces = [
            trace
            for trace in result["trace"]
            if trace["tool_name"] != "model_generation"
        ]
        evidence = result["evidence"]
        evidence_ids = {item["id"] for item in evidence}
        cited = set(re.findall(r"\[证据:([^\]]+)\]", result["answer"]))
        retrieval_ids = {
            eid
            for trace in traces
            if trace["tool_name"] == "rag_search"
            for eid in trace["evidence_ids"]
        }
        checks = {
            "runtime_catalog": {"rag_search", "financial_analysis"}.issubset(names),
            "both_capabilities_called": {"rag_search", "financial_analysis"}.issubset(
                {trace["tool_name"] for trace in traces}
            ),
            "finance_inputs_match": any(
                trace["tool_name"] == "financial_analysis"
                and all(
                    trace["input"].get(key) == value
                    for key, value in config["financial_input"].items()
                )
                for trace in traces
            ),
            "tools_completed": bool(traces)
            and all(trace["status"] == "success" for trace in traces),
            "private_source_positive_control": any(
                item["id"] in retrieval_ids
                and item["metadata"].get("record", {}).get("recordId")
                == config["expected_record_id"]
                and config["expected_text"] in item["content"]
                for item in evidence
            ),
            "private_fact_answered": config["expected_text"] in result["answer"],
            "each_tool_cited": bool(cited)
            and cited.issubset(evidence_ids)
            and all(set(trace["evidence_ids"]) & cited for trace in traces),
            "shared_run_id": bool(traces)
            and all(
                trace["metadata"]["run_id"] == execution["run_id"] for trace in traces
            ),
            "completed": execution["status"] == "success",
        }
        return {
            "scope": "configured_runtime_live_retrieval_finance_composition",
            "passed": all(checks.values()),
            "checks": checks,
            "run_id": execution["run_id"],
            "tool_names": [trace["tool_name"] for trace in traces],
            "evidence_count": len(evidence_ids),
            "catalog_count": len(names),
            "prompt_tokens": execution.get("prompt_tokens"),
            "completion_tokens": execution.get("completion_tokens"),
            "answer_review": "not_independently_reviewed",
        }


if __name__ == "__main__":
    try:
        report = asyncio.run(verify(json.loads(sys.stdin.readline())))
    except Exception as exc:  # noqa: BLE001 - credentials and provider payloads stay private
        report = {"passed": False, "error_type": type(exc).__name__}
    print(json.dumps(report, ensure_ascii=False))
    raise SystemExit(0 if report["passed"] else 1)
