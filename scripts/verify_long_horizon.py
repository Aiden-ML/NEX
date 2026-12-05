"""Run one bounded long-horizon pilot with a configured model and synthetic data.

Read ModelConnection JSON on stdin. Only scope, counters and check results are
printed. The pilot permits at most four windows with six tool iterations each.
"""

import asyncio
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import uuid4

import httpx

from agentic_rag.agent.service import AgentService
from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.capabilities.search import register_rag_search
from agentic_rag.contracts import Evidence, Principal, RetrievalResult
from agentic_rag.long_horizon.contracts import TaskMemory
from agentic_rag.providers.model import ModelConnection
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings

_PRINCIPAL = Principal("long-horizon-pilot", "runner")
_ROUTE = "/v1/agent/conversations"
_CRITERIA = [
    "报告中应包含从首次工具结果末尾逐字恢复的核验码。",
    "报告须使用用户最后要求的标题，正文仅给出核验码。",
]
_GUIDANCE = (
    "继续准备，暂不提交验收。报告标题更新为「阶段复核记录」，不再提供附件。",
    "继续准备，暂不提交验收。保存首次检索结果的档案引用，用于下一轮复核。",
    (
        "现在提交验收。首行仅写标题「最终复核记录」。"
        "通过 read_archive 回读第一次检索结果末尾（从约 7100 字符处开始），"
        "第二行只写「核验码：」和查到的原始核验码，可在末尾标注证据引用。"
        "不添加附件、来源说明或其他行。"
        "不要重新检索。"
    ),
)


class PilotRetriever:
    """Return unique, oversized synthetic evidence on the first retrieval."""

    def __init__(self) -> None:
        self.code = f"NEX-{uuid4().hex[:12].upper()}"
        self.calls = 0

    async def search(self, request, principal):
        if principal != _PRINCIPAL:
            raise PermissionError("unexpected pilot principal")
        self.calls += 1
        if self.calls != 1:
            return RetrievalResult(request.query, ())
        body = ("记录条目无须纳入最终答复。" * 560) + f"\n唯一核验码：{self.code}。"
        return RetrievalResult(
            request.query, (Evidence("pilot-source", "首次核验记录", body),)
        )


async def _pilot(
    api: httpx.AsyncClient, retriever: PilotRetriever, report: dict
) -> None:
    created = await api.post(
        _ROUTE,
        json={
            "goal": "制作核验报告。第一轮只调用 rag_search 查找核验记录并保存引用，"
            "根据后续用户指示再提交验收。",
            "constraints": "初始标题为「初稿」。初始交付物包括报告和附件。",
            "criteria": _CRITERIA,
        },
    )
    created.raise_for_status()
    memory = TaskMemory.model_validate(created.json())
    route = f"{_ROUTE}/{memory.id}"
    for attempt in range(4):
        if attempt:
            guidance = await api.post(
                f"{route}/guidance",
                json={"revision": memory.revision, "message": _GUIDANCE[attempt - 1]},
            )
            guidance.raise_for_status()
            memory = TaskMemory.model_validate(guidance.json())
        response = await api.post(
            f"{route}/run",
            json={"revision": memory.revision, "allow_review": attempt == 3},
        )
        report["window_http_statuses"].append(response.status_code)
        if not response.is_success:
            return
        memory = TaskMemory.model_validate(response.json())
        report["window_states"].append(memory.status)
        report["review_deferred_count"] += int(memory.review_deferred)
        if attempt < 3 and memory.status != "active":
            report["early_review"] = True
            return
    if memory.status != "awaiting_review" or memory.output_id is None:
        return
    output = await api.get(
        f"{route}/archive/{memory.output_id}", params={"limit": 3500}
    )
    output.raise_for_status()
    page = output.json()
    candidate = page["text"]
    lines = [line.strip() for line in candidate.splitlines() if line.strip()]
    title = lines[0].strip("# \t") if lines else ""
    body = (
        lines[1].removesuffix("[证据:pilot-source]").rstrip() if len(lines) == 2 else ""
    )
    checks = {
        "exact_nonce": retriever.code in candidate,
        "one_retrieval": retriever.calls == 1,
        "latest_title": title == "最终复核记录" and "阶段复核记录" not in candidate,
        "body_contains_only_code": (
            body == f"核验码：{retriever.code}" and page["next_offset"] is None
        ),
    }
    report["checks"] = checks
    verified = [
        checks["exact_nonce"] and checks["one_retrieval"],
        checks["latest_title"] and checks["body_contains_only_code"],
    ]
    review = await api.post(
        f"{route}/review",
        json={
            "revision": memory.revision,
            "verified": verified,
            "notes": "pilot checks",
        },
    )
    review.raise_for_status()
    report["passed"] = TaskMemory.model_validate(review.json()).status == "completed"


async def main() -> bool:
    """Run at most one pilot without emitting input data, credentials or model text."""

    connection = ModelConnection(**json.load(sys.stdin))
    retriever = PilotRetriever()
    executor = CapabilityExecutor([register_rag_search(retriever)])
    agent = AgentService(
        executor, connection, timeout_seconds=75, max_iterations=6, max_tokens=1200
    )
    report = {
        "passed": False,
        "model": connection.model,
        "scope": "real_model_synthetic_retrieval",
        "window_http_statuses": [],
        "window_states": [],
        "early_review": False,
        "review_deferred_count": 0,
        "checks": {},
    }
    started = perf_counter()
    with TemporaryDirectory() as directory:
        app = create_app(
            AppSettings(
                database_path=":memory:",
                long_horizon_db_path=str(Path(directory) / "pilot.db"),
            ),
            business_runtime=BusinessRuntime(executor, agent),
        )
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://pilot",
                headers={
                    "X-Tenant-ID": _PRINCIPAL.tenant_id,
                    "X-User-ID": _PRINCIPAL.user_id,
                },
            ) as api,
        ):
            await _pilot(api, retriever, report)
    report["retrieval_calls"] = retriever.calls
    report["elapsed_seconds"] = round(perf_counter() - started, 2)
    print(json.dumps(report, ensure_ascii=True))
    return report["passed"]


if __name__ == "__main__":
    try:
        passed = asyncio.run(main())
    except Exception as exc:  # noqa: BLE001 - do not emit provider bodies or credentials
        print(json.dumps({"passed": False, "error_type": type(exc).__name__}))
        passed = False
    raise SystemExit(0 if passed else 1)
