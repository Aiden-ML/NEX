"""Verify real EPS fallback through normal runtime, authenticated API and Agent.

Provide native finance/model configuration through AGENTIC_RAG_* deployment env.
Read stdin JSON with tenant_id, user_id and optional ticker (default KO). Requires
real providers and model quota. Output contains checks and run metadata only.
Passing means the EPS-only partial contract is preserved, not complete revenue
coverage or independent financial correctness. This is ASGI, not network testing.
"""

import asyncio
import json
import math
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
    """Require observed EPS, missing revenue, correlated partial traces and citations."""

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
    ticker = config.get("ticker", "KO")
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://acceptance"
        ) as client,
    ):
        direct = await client.post(
            "/v1/capabilities/earnings_analysis/execute",
            headers=headers,
            json={"arguments": {"ticker": ticker}},
        )
        direct.raise_for_status()
        capability = direct.json()
        output = capability["output"]
        earnings = output["structured_data"]["data"]["earnings_data"]
        api_evidence = output["evidence"]
        snapshots = [
            json.loads(item["content"])["selected_result_fields"]
            for item in api_evidence
        ]
        response = await client.post(
            "/v1/agent/chat",
            headers=headers,
            json={
                "message": f"请调用 earnings_analysis 分析 {ticker} 最近可取得的 EPS 业绩数据。"
                "只需这一个工具，简短报告观测季度数、EPS口径与平均超预期；"
                "明确说明营收预期缺失且整体结果不完整，不推断缺失数值，并引用实际计算快照。"
            },
        )
        response.raise_for_status()
        agent = response.json()
        result = agent["response"]
        traces = [t for t in result["trace"] if t["tool_name"] != "model_generation"]
        evidence = result["evidence"]
        ids = {item["id"] for item in evidence}
        cited = set(re.findall(r"\[证据:([^\]]+)\]", result["answer"]))
        avg = earnings.get("avg_eps_surprise_pct")
        checks = {
            "observed_eps": bool(earnings.get("surprises"))
            and isinstance(avg, (int, float))
            and math.isfinite(avg),
            "source_methodology": earnings.get("data_source")
            == "platform_yahoo_earnings"
            and earnings.get("eps_methodology") == "normalized_non_gaap",
            "revenue_missing": "avg_revenue_surprise_pct" in earnings
            and earnings["avg_revenue_surprise_pct"] is None,
            "capability_partial_trace": output["status"] == "partial"
            and capability["trace"]["status"] == "partial"
            and capability["trace"]["metadata"]["run_id"] == capability["run_id"],
            "snapshot_preserves_coverage": bool(snapshots)
            and all(
                "avg_revenue_surprise_pct" in item
                and item["avg_revenue_surprise_pct"] is None
                and item.get("eps_methodology") == "normalized_non_gaap"
                for item in snapshots
            ),
            "agent_called_earnings": any(
                t["tool_name"] == "earnings_analysis"
                or (
                    t["tool_name"] == "financial_analysis"
                    and t["input"].get("analysis") == "earnings_analysis"
                )
                for t in traces
            ),
            "agent_partial_trace": bool(traces)
            and all(
                t["status"] == "partial" and t["metadata"]["run_id"] == agent["run_id"]
                for t in traces
            )
            and agent["status"] == "partial",
            "valid_citations": bool(cited)
            and cited.issubset(ids)
            and all(set(t["evidence_ids"]) & cited for t in traces),
            "answer_mentions_revenue_gap": bool(
                re.search(
                    r"(?:营收|收入).{0,25}(?:缺失|未提供|不可用|无法|没有|不完整)",
                    result["answer"],
                )
            ),
            "answer_mentions_methodology": any(
                term in result["answer"].lower()
                for term in ("non-gaap", "normalized", "非gaap", "非 gaap")
            ),
        }
        return {
            "scope": "live_authenticated_earnings_runtime_and_agent",
            "passed": all(checks.values()),
            "checks": checks,
            "capability_run_id": capability["run_id"],
            "agent_run_id": agent["run_id"],
            "status": agent["status"],
            "observed_periods": len(earnings["surprises"]),
            "api_evidence_count": len(api_evidence),
            "agent_evidence_count": len(evidence),
            "tool_names": [t["tool_name"] for t in traces],
            "prompt_tokens": agent.get("prompt_tokens"),
            "completion_tokens": agent.get("completion_tokens"),
            "answer_review": "machine_contract_checks_only",
        }


if __name__ == "__main__":
    try:
        report = asyncio.run(verify(json.loads(sys.stdin.readline())))
    except Exception as exc:  # noqa: BLE001 - no credentials or provider payloads in output
        report = {"passed": False, "error_type": type(exc).__name__}
    print(json.dumps(report, ensure_ascii=False))
    raise SystemExit(0 if report["passed"] else 1)
