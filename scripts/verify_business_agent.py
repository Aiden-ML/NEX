"""Verify real API inference and Fast Agent tool calling against a named fixture.

Read ModelConnection JSON from stdin so credentials are not command arguments or
files. This checks the model/Agent/executor chain, not a live PipesHub service.
Only a small result report is printed; credentials and provider errors are not.
"""

import argparse
import asyncio
import json
import sys
from dataclasses import asdict
from uuid import uuid4

import httpx

from agentic_rag.agent.service import AgentService
from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.capabilities.search import register_rag_search
from agentic_rag.contracts import Evidence, Principal, RetrievalResult
from agentic_rag.providers.model import ModelConnection
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings


async def main() -> None:
    """Require observed tool execution, fixture answer and an actual citation."""

    connection = ModelConnection(**json.loads(sys.stdin.readline()))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", action="store_true")
    arguments = parser.parse_args()
    expected = f"NEX-{uuid4().hex[:12]}"
    calls = []

    class FixtureRetriever:
        async def search(self, request, principal):
            calls.append(principal)
            return RetrievalResult(
                request.query,
                (
                    Evidence(
                        "fixture:1", "联调测试资料", f"本次企业测试暗号为 {expected}。"
                    ),
                ),
            )

    executor = CapabilityExecutor([register_rag_search(FixtureRetriever())])
    service = AgentService(
        executor, connection, timeout_seconds=90, max_iterations=3, max_tokens=600
    )
    principal = Principal("smoke-tenant", "smoke-user")
    message = "请调用 rag_search 查询企业测试暗号，回答暗号并引用证据。"
    if arguments.api:
        secret = uuid4().hex
        runtime = BusinessRuntime(executor, service)
        app = create_app(
            AppSettings(
                database_path=":memory:", auth_mode="bearer", auth_secret=secret
            ),
            business_runtime=runtime,
        )
        token = HmacBearerAuthenticator(secret).create_token(principal)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://smoke"
            ) as client,
        ):
            response = await client.post(
                "/v1/agent/chat",
                json={"message": message},
                headers={"Authorization": f"Bearer {token}"},
            )
            response.raise_for_status()
            payload = response.json()
    else:
        payload = asdict(await service.ask(message, principal))
    answer = payload["response"]["answer"]
    passed = (
        bool(calls)
        and all(item == principal for item in calls)
        and expected in answer
        and "[证据:fixture:1]" in answer
        and payload["status"] == "success"
    )
    print(
        json.dumps(
            {
                "passed": passed,
                "model": connection.model,
                "retrieval": "explicit_test_fixture",
                "tool_calls": len(calls),
                "status": payload["status"],
                "entrypoint": "/v1/agent/chat (ASGI)"
                if arguments.api
                else "AgentService.ask",
                "stop_reason": payload["response"]["stop_reason"],
                "prompt_tokens": payload["prompt_tokens"],
                "completion_tokens": payload["completion_tokens"],
                "traces": payload["response"]["trace"],
            },
            ensure_ascii=False,
        )
    )
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as exc:  # noqa: BLE001 - keep provider credentials out of CLI tracebacks
        print(json.dumps({"passed": False, "error_type": type(exc).__name__}))
        raise SystemExit(1) from None
