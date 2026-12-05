"""Verify live PipesHub retrieval, ACLs and optional Fast Agent composition.

Read JSON on stdin with base_url, tenant_id, owner and other. Each account has
user_id, token, record_id and expected_text for an already indexed private test
document. Use ordinary upstream users with disjoint document access. Optional
model_connection enables --agent: a real authenticated ASGI request combining
rag_search with a configured research capability. This script creates upstream
conversations when --agent is used. It never prints credentials or passages.
"""

import argparse
import asyncio
import json
import re
import sys
from uuid import uuid4

import httpx

from agentic_rag.agent.service import AgentService
from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.capabilities.research import register_research_capabilities
from agentic_rag.capabilities.search import register_rag_search
from agentic_rag.contracts import Principal, RetrievalRequest
from agentic_rag.providers.model import ModelConnection
from agentic_rag.providers.pipeshub_gateway import PipesHubBinding, PipesHubGateway
from agentic_rag.retrieval.pipeshub import RetrievalError
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings


def record_id(evidence) -> str | None:
    """Read the graph identity from either retrieve or research evidence."""

    metadata = evidence.metadata
    return metadata.get("recordId") or metadata.get("record", {}).get("recordId")


async def verify(config: dict, *, agent: bool) -> dict:
    """Fail closed on missing positive controls or unauthorized source exposure."""

    owner, other = config["owner"], config["other"]
    tenant = config["tenant_id"]
    if owner["record_id"] == other["record_id"] or owner["user_id"] == other["user_id"]:
        raise ValueError("Use distinct users and private records")
    if not owner["expected_text"] or not other["expected_text"]:
        raise ValueError("Positive-control texts are required")
    gateway = PipesHubGateway(
        config["base_url"],
        tuple(
            PipesHubBinding(tenant, account["user_id"], account["token"])
            for account in (owner, other)
        ),
    )
    principal = Principal(tenant, owner["user_id"])
    other_principal = Principal(tenant, other["user_id"])
    query = config["query"]
    try:
        owned = await gateway.search(RetrievalRequest(query), principal)
        denied = await gateway.search(RetrievalRequest(query), other_principal)
        own_control = await gateway.search(
            RetrievalRequest(config.get("other_query", query)), other_principal
        )
        spoofed = await gateway.search(
            RetrievalRequest(query), Principal(tenant, other["user_id"], owner["token"])
        )
        try:
            scoped = await gateway.search(
                RetrievalRequest(query, filters={"recordsExact": [owner["record_id"]]}),
                other_principal,
            )
            scoped_denied = scoped.status == "success" and not scoped.evidence
        except RetrievalError as exc:
            # Native scoped reads may hide a forbidden record behind 404.
            scoped_denied = str(exc).endswith(("HTTP 403", "HTTP 404"))
        checks = {
            "owner_positive_control": owned.status == "success"
            and any(
                record_id(item) == owner["record_id"]
                and owner["expected_text"] in item.content
                for item in owned.evidence
            ),
            "other_positive_control": own_control.status == "success"
            and any(
                record_id(item) == other["record_id"]
                and other["expected_text"] in item.content
                for item in own_control.evidence
            ),
            "other_cannot_read_owner": denied.status == "success"
            and all(
                record_id(item) != owner["record_id"]
                and owner["expected_text"] not in item.content
                for item in denied.evidence
            ),
            "explicit_private_record_denied": scoped_denied,
            "caller_token_cannot_override_binding": spoofed.status == "success"
            and all(
                record_id(item) != owner["record_id"]
                and owner["expected_text"] not in item.content
                for item in spoofed.evidence
            ),
        }
        report = {"scope": "live_pipeshub_private_records", "checks": checks}
        if agent:
            report["agent"] = await verify_agent(config, gateway, principal)
            checks["authenticated_agent_composition"] = report["agent"]["passed"]
        report["passed"] = all(checks.values())
        return report
    finally:
        await gateway.close()


async def verify_agent(config: dict, gateway, principal: Principal) -> dict:
    """Call the public ASGI endpoint with real models and upstream capabilities."""

    expected_tools = set(config["agent_expected_tools"])
    if "rag_search" not in expected_tools or len(expected_tools) < 2:
        raise ValueError("Require retrieval and at least one research tool")
    executor = CapabilityExecutor(
        [register_rag_search(gateway), *register_research_capabilities(gateway)]
    )
    service = AgentService(
        executor,
        ModelConnection(**config["model_connection"]),
        timeout_seconds=240,
        max_iterations=5,
        max_tokens=1200,
    )
    secret = uuid4().hex
    app = create_app(
        AppSettings(database_path=":memory:", auth_mode="bearer", auth_secret=secret),
        business_runtime=BusinessRuntime(executor, service),
    )
    bearer = HmacBearerAuthenticator(secret).create_token(principal)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://acceptance"
        ) as client,
    ):
        response = await client.post(
            "/v1/agent/chat",
            json={"message": config["agent_message"]},
            headers={"Authorization": f"Bearer {bearer}"},
        )
    if response.status_code != 200:
        return {"passed": False, "http_status": response.status_code}
    payload = response.json()
    answer = payload["response"]
    traces = [
        item for item in answer["trace"] if item["tool_name"] != "model_generation"
    ]
    evidence_ids = {item["id"] for item in answer["evidence"]}
    cited = set(re.findall(r"\[证据:([^\]]+)\]", answer["answer"]))
    checks = {
        "expected_tools_called": expected_tools.issubset(
            {item["tool_name"] for item in traces}
        ),
        "all_tools_succeeded": bool(traces)
        and all(item["status"] == "success" for item in traces),
        "expected_fact_answered": config["owner"]["expected_text"] in answer["answer"],
        "each_tool_cited": bool(cited)
        and cited.issubset(evidence_ids)
        and all(set(item["evidence_ids"]) & cited for item in traces),
        "shared_run_id": all(
            item["metadata"]["run_id"] == payload["run_id"] for item in traces
        ),
        "completed": payload["status"] == "success",
    }
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "run_id": payload["run_id"],
        "tool_names": [item["tool_name"] for item in traces],
        "evidence_count": len(evidence_ids),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", action="store_true")
    arguments = parser.parse_args()
    try:
        result = asyncio.run(
            verify(json.loads(sys.stdin.readline()), agent=arguments.agent)
        )
    except Exception as exc:  # noqa: BLE001 - do not print provider bodies or credentials
        result = {"passed": False, "error_type": type(exc).__name__}
    print(json.dumps(result))
    raise SystemExit(0 if result["passed"] else 1)
