"""Business-level adapters over FinRobot's completed pipelines.

The platform exposes business capabilities instead of FinRobot module names.
FinRobot remains responsible for data providers, deterministic calculations,
pipeline validation and artifact construction.
"""

import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from agentic_rag.contracts import ToolTrace
from agentic_rag.financial_data.native_peers import normalize_native_peer_request


@dataclass(frozen=True, slots=True)
class CapabilityDefinition:
    """Stable business name and routing metadata for one capability."""

    name: str
    pipeline_key: str
    description: str
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CapabilityResult:
    """Platform result independent of FinRobot's Pydantic result model."""

    capability: str
    ticker: str
    summary: str
    structured_data: Mapping[str, Any] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    artifact_id: str | None = None


FINROBOT_CAPABILITIES: tuple[CapabilityDefinition, ...] = (
    CapabilityDefinition(
        name="equity_research_report",
        pipeline_key="research",
        description=("生成包含财务数据、估值、同行、催化剂和投资论点的股票研究报告。"),
        aliases=("stock_research", "financial_research"),
    ),
    CapabilityDefinition(
        name="valuation_analysis",
        pipeline_key="dcf",
        description="执行 DCF 估值，输出 WACC、内在价值和敏感性分析。",
        aliases=("dcf_valuation", "intrinsic_value"),
    ),
    CapabilityDefinition(
        name="peer_comparison",
        pipeline_key="comps",
        description="执行可比公司分析，输出同行选择、估值倍数和统计比较；可指定 3–10 家同上市市场同行，省略时使用原生自动选择。",
        aliases=("competitor_analysis", "trading_comps"),
    ),
    CapabilityDefinition(
        name="earnings_analysis",
        pipeline_key="earnings",
        description="分析盈利质量、业绩超预期、落差趋势和 EPS 变化。",
    ),
    CapabilityDefinition(
        name="investment_committee_memo",
        pipeline_key="ic-memo",
        description="生成包含 DCF、LBO 和投资门槛判断的投资委员会备忘录。",
        aliases=("ic_memo", "investment_memo"),
    ),
    CapabilityDefinition(
        name="buyout_analysis",
        pipeline_key="lbo",
        description="执行 LBO 分析，输出杠杆收购回报、IRR 和 MOIC。",
        aliases=("lbo_analysis",),
    ),
    CapabilityDefinition(
        name="dividend_valuation",
        pipeline_key="ddm",
        description="执行股利折现估值，适用于股利驱动型企业和金融机构。",
        aliases=("ddm_valuation",),
    ),
)


class PipelineRunner(Protocol):
    """Adapter contract for executing an existing finance pipeline with trusted dependencies."""

    async def run(
        self,
        pipeline_key: str,
        *,
        ticker: str,
        deps: Any,
        agents: Mapping[str, Any],
        peers: tuple[str, ...] | None = None,
    ) -> Any:
        """Execute one existing domain pipeline."""


class FinRobotPipelineRunner:
    """Lazy adapter for FinRobot's pipeline registry."""

    async def run(
        self,
        pipeline_key: str,
        *,
        ticker: str,
        deps: Any,
        agents: Mapping[str, Any],
        peers: tuple[str, ...] | None = None,
    ) -> Any:
        from finrobot.engine.pipelines.registry import get_pipeline_spec

        pipeline = get_pipeline_spec(pipeline_key).factory(dict(agents))
        if pipeline_key == "earnings":
            from agentic_rag.providers.earnings import configure_earnings_pipeline

            configure_earnings_pipeline(pipeline)
        options = {"peers": list(peers)} if peers is not None else {}
        return await pipeline.execute(deps, ticker, **options)


class FinRobotCapabilityService:
    """Route business capability names to FinRobot pipelines."""

    def __init__(self, runner: PipelineRunner | None = None) -> None:
        self._runner = runner or FinRobotPipelineRunner()
        self._definitions = {item.name: item for item in FINROBOT_CAPABILITIES}
        for item in FINROBOT_CAPABILITIES:
            for alias in item.aliases:
                self._definitions[alias] = item

    def definitions(self) -> tuple[CapabilityDefinition, ...]:
        """Return canonical capabilities, excluding aliases."""

        return FINROBOT_CAPABILITIES

    async def execute(
        self,
        capability: str,
        *,
        ticker: str,
        deps: Any,
        agents: Mapping[str, Any],
        peers: tuple[str, ...] | None = None,
    ) -> CapabilityResult:
        """Execute a named capability and preserve native output and warnings.

        Explicit peers apply only to peer_comparison (including its aliases),
        are validated before the runner, and bypass native automatic selection.
        When omitted no new runner keyword is passed, preserving legacy runners.
        Invalid peer sets or use with other methods raise ValueError before I/O.
        """

        definition = self._definitions.get(capability)
        if definition is None:
            raise KeyError(f"Unknown financial capability: {capability}")
        if not ticker.strip():
            raise ValueError("ticker must not be empty")
        options = {}
        if peers is not None:
            if definition.name != "peer_comparison":
                raise ValueError("peers requires peer_comparison")
            ticker, peers = normalize_native_peer_request(ticker, peers)
            options["peers"] = peers

        result = await self._runner.run(
            definition.pipeline_key,
            ticker=ticker.strip().upper(),
            deps=deps,
            agents=agents,
            **options,
        )
        return CapabilityResult(
            capability=definition.name,
            ticker=ticker.strip().upper(),
            summary=result.format_summary(),
            structured_data=dict(result.structured_data),
            warnings=tuple(result.collect_warnings()),
            artifact_id=result.artifact_id,
        )


def build_finrobot_tools(
    service: FinRobotCapabilityService,
    *,
    deps: Any,
    agents: Mapping[str, Any],
    trace_sink: Callable[[ToolTrace], None] | None = None,
) -> list[Callable[..., Awaitable[dict[str, Any]]]]:
    """Build Agent tools for the canonical FinRobot business capabilities."""

    tools: list[Callable[..., Awaitable[dict[str, Any]]]] = []
    for definition in service.definitions():
        tools.append(
            _build_tool(
                service,
                definition,
                deps=deps,
                agents=agents,
                trace_sink=trace_sink,
            )
        )
    return tools


def _build_tool(
    service: FinRobotCapabilityService,
    definition: CapabilityDefinition,
    *,
    deps: Any,
    agents: Mapping[str, Any],
    trace_sink: Callable[[ToolTrace], None] | None,
) -> Callable[..., Awaitable[dict[str, Any]]]:
    async def capability_tool(ticker: str) -> dict[str, Any]:
        """Run the selected financial business capability for a ticker."""

        started_at = time.perf_counter()
        try:
            result = await service.execute(
                definition.name,
                ticker=ticker,
                deps=deps,
                agents=agents,
            )
        except Exception as exc:
            if trace_sink:
                trace_sink(
                    ToolTrace(
                        tool_name=definition.name,
                        input={"ticker": ticker},
                        status="error",
                        error=str(exc),
                        latency_ms=(time.perf_counter() - started_at) * 1000,
                    )
                )
            raise

        if trace_sink:
            trace_sink(
                ToolTrace(
                    tool_name=definition.name,
                    input={"ticker": ticker},
                    status="success",
                    latency_ms=(time.perf_counter() - started_at) * 1000,
                    metadata={
                        "capability": result.capability,
                        "artifact_id": result.artifact_id,
                        "warning_count": len(result.warnings),
                    },
                )
            )
        return {
            "capability": result.capability,
            "ticker": result.ticker,
            "summary": result.summary,
            "structured_data": dict(result.structured_data),
            "warnings": list(result.warnings),
            "artifact_id": result.artifact_id,
        }

    capability_tool.__name__ = definition.name
    capability_tool.__doc__ = definition.description
    return capability_tool
