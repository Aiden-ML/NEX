"""Check native FinRobot assembly and API inference without a desktop server.

Read ModelConnection JSON on stdin. This verifies the native sub-agent factory
and real model connection; pipeline/provider acceptance is a separate check.
"""

import argparse
import asyncio
import json
import sys
from tempfile import TemporaryDirectory
from typing import Literal

from financial_checks import check_financial_output
from pydantic import BaseModel

from agentic_rag.capabilities.contracts import CapabilityError, ExecutionContext
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.capabilities.finance import register_financial_capabilities
from agentic_rag.capabilities.finrobot import FinRobotCapabilityService
from agentic_rag.contracts import Principal
from agentic_rag.providers.finrobot import FinRobotRuntime
from agentic_rag.providers.model import ModelConnection


async def main() -> None:
    """Require native resource assembly and a real inference response."""

    connection = ModelConnection(**json.loads(sys.stdin.readline()))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pipeline", default=None)
    parser.add_argument(
        "--all",
        action="store_true",
        help="Run every registered native financial method sequentially",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=140,
        help="Seconds per financial method (queue included)",
    )
    parser.add_argument("--ticker", default="AAPL")
    parser.add_argument(
        "--peers",
        nargs="+",
        help="Explicit native peers; requires --pipeline peer_comparison",
    )
    parser.add_argument(
        "--structured",
        action="store_true",
        help="Verify native typed output through the configured model factory",
    )
    arguments = parser.parse_args()
    if arguments.peers is not None and (
        arguments.pipeline != "peer_comparison" or arguments.all
    ):
        parser.error("--peers requires only --pipeline peer_comparison")
    if arguments.timeout <= 0 or arguments.timeout > 600:
        parser.error("timeout must be between 0 and 600 seconds")
    with TemporaryDirectory(prefix="agentic-rag-finance-") as directory:
        runtime = FinRobotRuntime(connection, directory)
        if arguments.pipeline or arguments.all:
            service = FinRobotCapabilityService()
            names = (
                [item.name for item in service.definitions()]
                if arguments.all
                else [arguments.pipeline]
            )
            reports = []
            for name in names:
                executor = CapabilityExecutor(
                    register_financial_capabilities(service, runtime.resources),
                    timeout_seconds=arguments.timeout,
                )
                print(json.dumps({"event": "started", "capability": name}), flush=True)
                try:
                    inputs = {"ticker": arguments.ticker}
                    if arguments.peers is not None:
                        inputs["peers"] = arguments.peers
                    execution = await executor.execute(
                        name,
                        inputs,
                        Principal("smoke", "smoke"),
                    )
                except CapabilityError as exc:
                    report = {
                        "capability": name,
                        "pipeline_returned": False,
                        "error_code": exc.code,
                    }
                    reports.append(report)
                    print(json.dumps(report), flush=True)
                    continue
                data = execution.output.structured_data["data"]
                checks = check_financial_output(
                    execution.output.structured_data["analysis"], data
                )
                observed_peers = []
                if arguments.peers is not None:
                    benchmark = data.get("statistical_bench")
                    if isinstance(benchmark, dict):
                        observed_peers = [
                            item.get("ticker")
                            for item in benchmark.get("peers", [])
                            if isinstance(item, dict)
                        ]
                    requested = {p.strip().upper() for p in arguments.peers}
                    checks["only_requested_peers"] = bool(observed_peers) and set(
                        observed_peers
                    ).issubset(requested)
                report = {
                    "pipeline_returned": True,
                    "capability": execution.capability,
                    "status": execution.output.status,
                    "structured_keys": sorted(data),
                    "output_contract_checks": checks,
                    "warnings": list(execution.output.warnings),
                    "summary_length": len(execution.output.summary),
                    "financial_acceptance": "output_contract_only"
                    if checks and all(checks.values())
                    else "not_assessed",
                }
                historical = data.get("historical_data")
                earnings = data.get("earnings_data")
                if isinstance(earnings, dict):
                    report["earnings_observation"] = {
                        key: earnings.get(key)
                        for key in (
                            "data_source",
                            "date_basis",
                            "eps_methodology",
                            "beat_rate",
                            "avg_eps_surprise_pct",
                            "avg_revenue_surprise_pct",
                        )
                    }
                    report["earnings_observation"]["periods"] = [
                        item["date"] for item in earnings.get("surprises", [])
                    ]
                if arguments.peers is not None:
                    report["requested_peers"] = arguments.peers
                    report["observed_peers"] = observed_peers
                    report["run_id"] = execution.run_id
                if isinstance(historical, dict):
                    report["data_source"] = historical.get("data_source")
                reports.append(report)
                print(json.dumps(report), flush=True)
            passed = all(
                item.get("pipeline_returned")
                and all(item.get("output_contract_checks", {}).values())
                and item.get("status") == "success"
                for item in reports
            )
            print(
                json.dumps(
                    {"event": "matrix_finished", "passed": passed, "reports": reports}
                ),
                flush=True,
            )
            if not passed:
                raise SystemExit(1)
            return
        async with asyncio.timeout(90):
            async with runtime.resources(
                ExecutionContext(Principal("smoke", "smoke"), "native-smoke")
            ) as native:
                assert set(native.agents) == {
                    "data",
                    "analysis",
                    "modeling",
                    "synthesis",
                    "report",
                }
                if arguments.structured:

                    class ReadyResult(BaseModel):
                        ready: Literal["NATIVE_READY"]

                    response = await native.agents["analysis"].run(
                        "Return ready=NATIVE_READY.",
                        deps=native.deps,
                        output_type=ReadyResult,
                    )
                else:
                    response = await native.agents["analysis"].run(
                        "Reply with exactly NATIVE_READY", deps=native.deps
                    )
                passed = "NATIVE_READY" in str(response.output)
                print(
                    json.dumps(
                        {
                            "passed": passed,
                            "model": connection.model,
                            "native_sub_agents": sorted(native.agents),
                            "structured_output": arguments.structured,
                        }
                    )
                )
                if not passed:
                    raise SystemExit(1)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as exc:  # noqa: BLE001 - never print provider payloads or credentials
        print(json.dumps({"passed": False, "error_type": type(exc).__name__}))
        raise SystemExit(1) from None
