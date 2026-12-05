"""Verify an indexed annual report through real retrieval and authenticated API.

Read one JSON object on stdin: base_url, tenant_id, user_id, token, record_id,
company, year and expected_texts (nonempty known source passages). Use an
ordinary user's token and an already indexed report. This creates one native
research conversation and consumes configured model quota. It prints checks,
identities and page references, never credentials or source passages. A passing
result establishes integration, not independent financial-content correctness.
"""

import asyncio
import json
import sys
from uuid import uuid4

import httpx

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.capabilities.research import register_research_capabilities
from agentic_rag.contracts import Principal, RetrievalRequest
from agentic_rag.providers.pipeshub_gateway import PipesHubBinding, PipesHubGateway
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.business_limits import BusinessLimits
from agentic_rag.runtime.config import AppSettings


def has_page_references(value) -> bool:
    """Accept positive page numbers; native ``[null]`` is not a page reference.

    >>> has_page_references([None])
    False
    >>> has_page_references([1, 143])
    True
    >>> has_page_references([0, True])
    False
    """

    pages = value if isinstance(value, list) else [value]
    return bool(pages) and all(type(page) is int and page > 0 for page in pages)


async def verify(config: dict) -> dict:
    """Require exact record scope, known source text, page references and trace."""

    expected = config["expected_texts"]
    if (
        not isinstance(expected, list)
        or not expected
        or any(not isinstance(text, str) or not text.strip() for text in expected)
    ):
        raise ValueError("Nonempty source positive controls are required")
    limits = BusinessLimits.from_env()
    principal = Principal(config["tenant_id"], config["user_id"])
    record = config["record_id"]
    gateway = PipesHubGateway(
        config["base_url"],
        (PipesHubBinding(principal.tenant_id, principal.user_id, config["token"]),),
        timeout_seconds=limits.pipeshub_timeout_seconds,
    )
    executor = CapabilityExecutor(
        register_research_capabilities(gateway),
        timeout_seconds=limits.capability_timeout_seconds,
    )
    secret = uuid4().hex
    app = create_app(
        AppSettings(database_path=":memory:", auth_mode="bearer", auth_secret=secret),
        business_runtime=BusinessRuntime(executor, pipeshub=gateway),
    )
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://acceptance"
        ) as client,
    ):
        retrieved = await gateway.search(
            RetrievalRequest(
                f"{config['company']} {config['year']} 年年度报告 "
                + " ".join(expected),
                filters={"recordsExact": [record]},
                rewrite_query=False,
            ),
            principal,
        )
        passages = "\n".join(item.content for item in retrieved.evidence)
        checks = {
            "known_source_text_retrieved": bool(retrieved.evidence)
            and all(text in passages for text in expected),
            "retrieval_exact_record": bool(retrieved.evidence)
            and all(
                item.metadata.get("record", {}).get("recordId") == record
                for item in retrieved.evidence
            ),
        }
        response = await client.post(
            "/v1/capabilities/annual_report_analysis/execute",
            headers={
                "Authorization": "Bearer "
                + HmacBearerAuthenticator(secret).create_token(principal)
            },
            json={
                "arguments": {
                    "company": config["company"],
                    "year": config["year"],
                    "record_ids": [record],
                }
            },
        )
        report = {
            "scope": "live_annual_report_integration",
            "checks": checks,
            "capability_timeout_seconds": limits.capability_timeout_seconds,
            "pipeshub_timeout_seconds": limits.pipeshub_timeout_seconds,
        }
        if response.status_code != 200:
            checks["business_http_success"] = False
            report["http_status"] = response.status_code
        else:
            execution = response.json()
            output = execution["output"]
            evidence = output["evidence"]
            passages = [
                item
                for item in evidence
                if item["metadata"].get("blockType") != "listed_facts"
            ]
            checks.update(
                {
                    "business_completed": output["status"] == "success",
                    "research_exact_record": bool(evidence)
                    and all(
                        item["metadata"].get("recordId") == record for item in evidence
                    ),
                    "page_references_present": bool(passages)
                    and all(
                        has_page_references(item["metadata"].get("pageNum"))
                        for item in passages
                    ),
                    "shared_trace": execution["trace"]["metadata"]["run_id"]
                    == execution["run_id"],
                }
            )
            report.update(
                {
                    "run_id": execution["run_id"],
                    "status": output["status"],
                    "evidence_count": len(evidence),
                    "pages": [item["metadata"].get("pageNum") for item in evidence],
                    "upstream_tools": output["structured_data"].get(
                        "upstream_tools", []
                    ),
                    "answer_review": "not_independently_reviewed",
                }
            )
        report["passed"] = all(checks.values())
        return report


if __name__ == "__main__":
    try:
        report = asyncio.run(verify(json.loads(sys.stdin.readline())))
    except Exception as exc:  # noqa: BLE001 - never print provider bodies or secrets
        report = {"passed": False, "error_type": type(exc).__name__}
    print(json.dumps(report, ensure_ascii=False))
    raise SystemExit(0 if report["passed"] else 1)
