"""Verify live Chinese statements through the executor/API and optional real Agent.

Read JSON on stdin: base_url and optional token, plus model_connection for
--agent. The script uses actual AKTools data, no FMP or SEC credentials. It
reports execution, source and citation checks; it does not audit issuer data or
make investment recommendations. Model calls consume the configured API quota.
"""

import argparse
import asyncio
import json
import math
import re
import sys
from datetime import date
from uuid import uuid4

import httpx

from agentic_rag.agent.service import AgentService
from agentic_rag.api.app import create_app
from agentic_rag.capabilities.china_finance import ChinaFinancialService
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.capabilities.finance import register_financial_capabilities
from agentic_rag.contracts import Principal
from agentic_rag.financial_data.china import ChinaSecurity
from agentic_rag.providers.china_finance import AktoolsFinancialClient
from agentic_rag.providers.model import ModelConnection
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings


async def verify(
    config: dict,
    ticker: str,
    period: str,
    *,
    agent: bool,
    market_date: str | None = None,
) -> dict:
    """Use the authenticated business API with a real Chinese data backend."""

    security = ChinaSecurity.parse(ticker)
    china = ChinaFinancialService(
        AktoolsFinancialClient(config["base_url"], token=config.get("token"))
    )
    executor = CapabilityExecutor(
        register_financial_capabilities(None, None, china=china)
    )
    connection = ModelConnection(**config["model_connection"]) if agent else None
    runtime = BusinessRuntime(
        executor,
        AgentService(executor, connection) if connection else None,
        china_finance=china,
    )
    secret = uuid4().hex
    principal = Principal("china-finance-acceptance", "analyst")
    headers = {
        "Authorization": "Bearer "
        + HmacBearerAuthenticator(secret).create_token(principal)
    }
    app = create_app(
        AppSettings(database_path=":memory:", auth_mode="bearer", auth_secret=secret),
        business_runtime=runtime,
    )
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://acceptance"
        ) as client,
    ):
        response = await client.post(
            "/v1/capabilities/financial_analysis/execute",
            json={
                "arguments": {
                    "ticker": ticker,
                    "market": "CN",
                    "report_date": period,
                    **(
                        {"include_market_data": True, "market_date": market_date}
                        if market_date
                        else {}
                    ),
                }
            },
            headers=headers,
        )
        if response.status_code != 200:
            return {"passed": False, "http_status": response.status_code}
        execution = response.json()
        data = execution["output"]["structured_data"]
        source_evidence = [
            item
            for item in execution["output"]["evidence"]
            if item["metadata"]["kind"] == "source_data"
        ]
        current_sources = [
            item
            for item in source_evidence
            if item["metadata"].get("purpose") == "current_period"
        ]
        market_sources = [
            item
            for item in source_evidence
            if item["metadata"].get("purpose") == "market_context"
        ]
        by_id = {item["id"]: json.loads(item["content"]) for item in source_evidence}
        calculation = next(
            json.loads(item["content"])
            for item in execution["output"]["evidence"]
            if item["metadata"]["kind"] == "computed_result"
        )
        selected = data["statements"]
        metrics = data["metrics"]
        numerator = selected["balance"]["values"]["total_liabilities"]
        denominator = selected["balance"]["values"]["total_assets"]
        growth_checks = []
        for name, field, years in (
            ("revenue_growth_yoy", "revenue", 1),
            ("net_profit_growth_yoy", "net_profit", 1),
            ("revenue_cagr_3y_same_period", "revenue", 3),
        ):
            ids = calculation["metric_source_evidence_ids"][name]
            if metrics[name] is None:
                growth_checks.append(not ids)
                continue
            if len(ids) != 2 or any(identifier not in by_id for identifier in ids):
                growth_checks.append(False)
                continue
            current, base = (by_id[identifier] for identifier in ids)
            current_period = date.fromisoformat(period)
            growth_checks.append(
                current["period_end"] == period
                and base["period_end"]
                == current_period.replace(year=current_period.year - years).isoformat()
                and base["values"][field] > 0
                and math.isclose(
                    metrics[name],
                    (current["values"][field] / base["values"][field]) ** (1 / years)
                    - 1,
                )
            )
        checks = {
            "exact_period": data["report_date"] == period,
            "cny_mainland_security": data["currency"] == "CNY"
            and data["ticker"] == security.ticker,
            "three_original_sources": len(current_sources) == 3
            and all(
                item["source_url"].startswith("https://quotes.sina.cn/")
                for item in source_evidence
                if item not in market_sources
            ),
            "finite_computed_values": all(
                value is None or math.isfinite(value) for value in metrics.values()
            ),
            "growth_comparison_sources_reproduce_values": all(growth_checks),
            "liabilities_ratio_matches_source": denominator is not None
            and denominator > 0
            and numerator is not None
            and math.isclose(metrics["liabilities_to_assets"], numerator / denominator),
            "source_trace_correlation": all(
                item["metadata"]["run_id"] == execution["run_id"]
                for item in source_evidence
            ),
            "complete_output": execution["output"]["status"] == "success",
        }
        report = {
            "scope": "live_chinese_financial_business_api",
            "checks": checks,
            "capability_run_id": execution["run_id"],
            "report_date": period,
            "ticker": data["ticker"],
            "currency": data["currency"],
            "source_evidence_count": len(source_evidence),
            "comparison_source_evidence_count": len(source_evidence)
            - len(current_sources)
            - len(market_sources),
            "market_source_evidence_count": len(market_sources),
            "growth_metrics": {
                name: metrics[name]
                for name in (
                    "revenue_growth_yoy",
                    "net_profit_growth_yoy",
                    "revenue_cagr_3y_same_period",
                )
            },
            "fmp_or_sec_used": False,
        }
        if market_date:
            market = data.get("market_context")
            checks["dated_china_market_sources"] = (
                bool(market) and len(market_sources) == 3
            )
            if market:
                checks["dated_china_market_sources"] = (
                    checks["dated_china_market_sources"]
                    and market["requested_date"] == market_date
                    and market["currency"] == "CNY"
                    and market["quote"]["adjustment"] == "unadjusted"
                    and market["capital"]["announcement_date"]
                    <= market["quote"]["date"]
                    <= market_date
                    and market["capital"]["effective_date"] <= market["quote"]["date"]
                    and market["treasury"]["date"] <= market["quote"]["date"]
                    and math.isclose(
                        market["capital"]["shares"],
                        market["capital"]["source_value_wan_shares"] * 10_000,
                    )
                    and math.isclose(
                        market["treasury"]["rate"],
                        market["treasury"]["source_percent"] / 100,
                    )
                    and set(market["source_evidence_ids"])
                    == {item["id"] for item in market_sources}
                )
                report["market_context"] = market
        if agent:
            response = await client.post(
                "/v1/agent/chat",
                headers=headers,
                json={
                    "message": f"请调用 financial_analysis 分析 A 股 {security.ticker}，market=CN，report_date={period}。列出营业收入、净利润、资产负债率、经营现金流/净利润、营收同比和三年同期间营收 CAGR。明确报告期、比较期与人民币单位，并引用每项数据或计算快照的证据。"
                    + (
                        f"另外请求 include_market_data=true，market_date={market_date}，列出未复权收盘价、股本和中国十年国债收益率，分别注明日期和单位，不进行估值。"
                        if market_date
                        else "只分析财务报表。"
                    )
                },
            )
            if response.status_code != 200:
                report["agent"] = {"passed": False, "http_status": response.status_code}
                checks["real_agent"] = False
            else:
                execution = response.json()
                result = execution["response"]
                traces = [
                    item
                    for item in result["trace"]
                    if item["tool_name"] != "model_generation"
                ]
                ids = {item["id"] for item in result["evidence"]}
                citations = set(re.findall(r"\[证据:([^\]]+)\]", result["answer"]))
                agent_checks = {
                    "financial_tool_called": any(
                        item["tool_name"] == "financial_analysis"
                        and item["input"].get("report_date") == period
                        for item in traces
                    ),
                    "all_tools_succeeded": bool(traces)
                    and all(item["status"] == "success" for item in traces),
                    "valid_source_citations": bool(citations)
                    and citations.issubset(ids),
                    "shared_run_id": all(
                        item["metadata"]["run_id"] == execution["run_id"]
                        for item in traces
                    ),
                    "completed": execution["status"] == "success",
                }
                if market_date:
                    agent_checks["market_inputs_and_evidence"] = (
                        any(
                            item["tool_name"] == "financial_analysis"
                            and item["input"].get("include_market_data") is True
                            and item["input"].get("market_date") == market_date
                            for item in traces
                        )
                        and sum(
                            item["metadata"].get("purpose") == "market_context"
                            for item in result["evidence"]
                        )
                        == 3
                    )
                report["agent"] = {
                    "passed": all(agent_checks.values()),
                    "checks": agent_checks,
                    "run_id": execution["run_id"],
                    "tool_calls": len(traces),
                    "evidence_count": len(ids),
                    "answer": result["answer"],
                    "answer_review": "unreviewed_acceptance_artifact",
                    "prompt_tokens": execution.get("prompt_tokens"),
                    "completion_tokens": execution.get("completion_tokens"),
                }
                checks["real_agent"] = report["agent"]["passed"]
        report["passed"] = all(checks.values())
        return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ticker", default="600519.SH")
    parser.add_argument("--period", default="2024-12-31")
    parser.add_argument("--agent", action="store_true")
    parser.add_argument(
        "--market-date", help="Also verify dated Chinese market context"
    )
    arguments = parser.parse_args()
    try:
        report = asyncio.run(
            verify(
                json.loads(sys.stdin.readline()),
                arguments.ticker,
                arguments.period,
                agent=arguments.agent,
                market_date=arguments.market_date,
            )
        )
    except Exception as exc:  # noqa: BLE001 - keep credentials and provider payloads private
        report = {"passed": False, "error_type": type(exc).__name__}
    print(json.dumps(report, ensure_ascii=False))
    raise SystemExit(0 if report["passed"] else 1)
