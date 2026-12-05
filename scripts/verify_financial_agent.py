"""Run a real Agent combining two native financial methods and citing results.

Read ModelConnection JSON on stdin. Both tools fetch actual financial data and
run native FinRobot pipelines. The check verifies orchestration and citation
identity, not independent financial correctness or suitability for investing.
"""

import argparse
import asyncio
import json
import re
import sys
from tempfile import TemporaryDirectory

from agentic_rag.agent.service import AgentService
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.capabilities.finance import register_financial_capabilities
from agentic_rag.capabilities.finrobot import FinRobotCapabilityService
from agentic_rag.contracts import Principal
from agentic_rag.providers.finrobot import FinRobotRuntime
from agentic_rag.providers.model import ModelConnection


async def main() -> None:
    """Require both named methods, shared correlation, evidence and final citations."""

    connection = ModelConnection(**json.loads(sys.stdin.readline()))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ticker", default="KO")
    arguments = parser.parse_args()
    with TemporaryDirectory(prefix="agentic-rag-financial-agent-") as directory:
        runtime = FinRobotRuntime(connection, directory)
        executor = CapabilityExecutor(
            register_financial_capabilities(
                FinRobotCapabilityService(), runtime.resources
            ),
            timeout_seconds=180,
        )
        service = AgentService(
            executor, connection, timeout_seconds=420, max_iterations=5, max_tokens=1000
        )
        result = await service.ask(
            f"请分别调用 valuation_analysis 和 dividend_valuation 为 {arguments.ticker} 计算 DCF 与股利折现估值。"
            "必须调用这两个独立工具，不要改用其他方法。用简短表格对比两种每股估值并分别引用计算快照，说明各自依赖的假设。",
            Principal("financial-smoke-tenant", "financial-smoke-user"),
        )
        tools = [
            item
            for item in result.response.trace
            if item.tool_name != "model_generation"
        ]
        expected = {"valuation_analysis", "dividend_valuation"}
        evidence_ids = {item.id for item in result.response.evidence}
        cited = set(re.findall(r"\[证据:([^\]]+)\]", result.response.answer))
        checks = {
            "both_native_capabilities": expected.issubset(
                {item.tool_name for item in tools}
            ),
            "all_tools_succeeded": all(item.status == "success" for item in tools),
            "shared_run_id": all(
                item.metadata.get("run_id") == result.run_id for item in tools
            ),
            "two_computation_snapshots": len(evidence_ids) >= 2
            and all(
                item.metadata.get("kind") == "computed_result"
                for item in result.response.evidence
            ),
            "all_snapshots_cited": bool(cited)
            and evidence_ids.issubset(cited)
            and cited.issubset(evidence_ids),
            "normal_completion": result.status == "success",
        }
        passed = all(checks.values())
        print(
            json.dumps(
                {
                    "passed": passed,
                    "scope": "real_financial_capability_composition",
                    "checks": checks,
                    "run_id": result.run_id,
                    "status": result.status,
                    "tools": [
                        {
                            "name": item.tool_name,
                            "status": item.status,
                            "evidence_ids": item.evidence_ids,
                        }
                        for item in tools
                    ],
                    "prompt_tokens": result.prompt_tokens,
                    "completion_tokens": result.completion_tokens,
                    "warnings": result.warnings,
                    "answer": result.response.answer,
                },
                ensure_ascii=True,
            ),
            flush=True,
        )
        if not passed:
            raise SystemExit(1)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as exc:  # noqa: BLE001 - keep credentials out of failure tracebacks
        print(
            json.dumps({"passed": False, "error_type": type(exc).__name__}), flush=True
        )
        raise SystemExit(1) from None
