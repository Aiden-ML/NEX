"""Verify real A-share peer statements through authenticated API and optional Agent.

Read one JSON object on stdin: base_url, optional token and model_connection
for --agent. Calls real financial data APIs and consumes model quota when
requested. Checks establish integration, arithmetic and citation identities;
they do not audit issuer data or independently validate business similarity.
"""

import argparse
import asyncio
import json
import math
import re
import sys
from statistics import median
from uuid import uuid4

import httpx

from agentic_rag.agent.service import AgentService
from agentic_rag.api.app import create_app
from agentic_rag.capabilities.china_finance import ChinaFinancialService
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.capabilities.finance import register_financial_capabilities
from agentic_rag.contracts import Principal
from agentic_rag.providers.china_finance import AktoolsFinancialClient
from agentic_rag.providers.model import ModelConnection
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings


async def verify(config: dict, *, agent: bool) -> dict:
    """Use three real companies for an exact-period comparison and model call."""

    china = ChinaFinancialService(
        AktoolsFinancialClient(config["base_url"], token=config.get("token"))
    )
    executor = CapabilityExecutor(
        register_financial_capabilities(None, None, china=china)
    )
    connection = ModelConnection(**config["model_connection"]) if agent else None
    service = AgentService(executor, connection) if connection else None
    secret = uuid4().hex
    app = create_app(
        AppSettings(database_path=":memory:", auth_mode="bearer", auth_secret=secret),
        business_runtime=BusinessRuntime(executor, service, china_finance=china),
    )
    headers = {
        "Authorization": "Bearer "
        + HmacBearerAuthenticator(secret).create_token(
            Principal("peer-acceptance", "analyst")
        )
    }
    arguments = {
        "ticker": "600519.SH",
        "market": "CN",
        "analysis": "peer_comparison",
        "peers": ["000858.SZ", "000568.SZ"],
        "report_date": "2024-12-31",
    }
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://acceptance"
        ) as client,
    ):
        response = await client.post(
            "/v1/capabilities/financial_analysis/execute",
            headers=headers,
            json={"arguments": arguments},
        )
        if response.status_code != 200:
            return {"passed": False, "http_status": response.status_code}
        execution = response.json()
        output = execution["output"]
        data = output["structured_data"]
        companies = data["companies"]
        checks = {
            "three_real_companies": [row["ticker"] for row in companies]
            == [arguments["ticker"], *arguments["peers"]],
            "all_statements_available": all(
                row["status"] == "success" for row in companies
            ),
            "exact_period_and_cny": data["report_date"] == arguments["report_date"]
            and data["currency"] == "CNY",
            "successful_business": output["status"] == "success",
            "shared_source_trace": all(
                e["metadata"]["run_id"] == execution["run_id"]
                for e in output["evidence"]
            ),
        }
        by_id = {e["id"]: e for e in output["evidence"]}
        numeric_checks = []
        for row in companies:
            if "metrics" not in row:
                numeric_checks.append(False)
                continue
            sources = [
                json.loads(by_id[eid]["content"])
                for eid in row["evidence_ids"]
                if by_id[eid]["metadata"].get("purpose") == "current_period"
            ]
            income = next(item for item in sources if "revenue" in item["values"])
            numeric_checks.append(
                income["period_end"] == arguments["report_date"]
                and row["revenue"] == income["values"]["revenue"]
                and math.isclose(
                    row["metrics"]["gross_margin"],
                    (income["values"]["revenue"] - income["values"]["cost_of_revenue"])
                    / income["values"]["revenue"],
                )
            )
        checks["company_values_match_sources"] = all(numeric_checks)
        valid_peers = [row for row in companies[1:] if "metrics" in row]
        checks["peer_median_excludes_target"] = len(valid_peers) == 2 and all(
            benchmark["peer_sample_size"] == 2
            and benchmark["contributing_tickers"] == arguments["peers"]
            and math.isclose(
                benchmark["peer_median"],
                median(row["metrics"][name] for row in valid_peers),
            )
            for name, benchmark in data["benchmarks"].items()
        )
        report = {
            "scope": "real_chinese_peer_comparison",
            "checks": checks,
            "run_id": execution["run_id"],
            "evidence_count": len(by_id),
            "report_date": data["report_date"],
            "tickers": [row["ticker"] for row in companies],
            "peer_selection": data["peer_selection"],
            "valuation_performed": False,
        }
        if agent:
            response = await client.post(
                "/v1/agent/chat",
                headers=headers,
                json={
                    "message": "请调用 financial_analysis，market=CN，analysis=peer_comparison，ticker=600519.SH，"
                    "peers=[000858.SZ,000568.SZ]，report_date=2024-12-31。比较三家营业收入和毛利率，"
                    "说明同行样本数及中位数，注明这是指定同行的报表比较而非估值，并引用各家公司和比较快照的证据。"
                },
            )
            if response.status_code != 200:
                report["agent"] = {"passed": False, "http_status": response.status_code}
                checks["real_agent"] = False
            else:
                result = response.json()
                traces = [
                    t
                    for t in result["response"]["trace"]
                    if t["tool_name"] != "model_generation"
                ]
                ids = {e["id"] for e in result["response"]["evidence"]}
                cited = set(
                    re.findall(r"\[证据:([^\]]+)\]", result["response"]["answer"])
                )
                agent_checks = {
                    "peer_tool_called": any(
                        t["tool_name"] == "financial_analysis"
                        and t["input"].get("analysis") == "peer_comparison"
                        and set(t["input"].get("peers", [])) == set(arguments["peers"])
                        and t["input"].get("report_date") == arguments["report_date"]
                        for t in traces
                    ),
                    "tools_completed": bool(traces)
                    and all(t["status"] == "success" for t in traces),
                    "valid_citations": bool(cited) and cited.issubset(ids),
                    "each_company_and_benchmark_cited": all(
                        any(
                            item["id"] in cited
                            and item["title"].startswith(symbol + " ")
                            for item in result["response"]["evidence"]
                        )
                        for symbol in report["tickers"]
                    )
                    and any(item.startswith("cn-peers:") for item in cited),
                    "shared_run_id": all(
                        t["metadata"]["run_id"] == result["run_id"] for t in traces
                    ),
                    "completed": result["status"] == "success",
                }
                report["agent"] = {
                    "passed": all(agent_checks.values()),
                    "checks": agent_checks,
                    "run_id": result["run_id"],
                    "tool_calls": len(traces),
                    "evidence_count": len(ids),
                    "prompt_tokens": result.get("prompt_tokens"),
                    "completion_tokens": result.get("completion_tokens"),
                    "answer_review": "not_independently_reviewed",
                }
                checks["real_agent"] = report["agent"]["passed"]
        report["passed"] = all(checks.values())
        return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", action="store_true")
    arguments = parser.parse_args()
    try:
        report = asyncio.run(
            verify(json.loads(sys.stdin.readline()), agent=arguments.agent)
        )
    except Exception as exc:  # noqa: BLE001 - do not disclose provider errors or credentials
        report = {"passed": False, "error_type": type(exc).__name__}
    print(json.dumps(report, ensure_ascii=False))
    raise SystemExit(0 if report["passed"] else 1)
