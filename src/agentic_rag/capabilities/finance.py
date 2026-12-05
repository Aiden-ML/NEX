"""Business financial analysis and named sub-capabilities over native pipelines."""

import re
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import date
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter, field_validator, model_validator

from agentic_rag.capabilities.china_finance import ChinaFinancialService
from agentic_rag.capabilities.china_peers import compare_china_peers
from agentic_rag.capabilities.contracts import (
    CapabilityError,
    CapabilityInput,
    CapabilityOutput,
    CapabilityRegistration,
    ExecutionContext,
)
from agentic_rag.capabilities.financial_evidence import build_financial_evidence
from agentic_rag.capabilities.financial_quality import financial_result_warnings
from agentic_rag.capabilities.finrobot import (
    FINROBOT_CAPABILITIES,
    FinRobotCapabilityService,
)
from agentic_rag.financial_data.china import ChinaSecurity
from agentic_rag.financial_data.native_peers import normalize_native_peer_request
from agentic_rag.providers.finrobot import FinRobotResources


class TickerInput(CapabilityInput):
    """Market ticker accepted by the native provider chain."""

    ticker: str = Field(min_length=1, max_length=40)


class NativePeerComparisonInput(TickerInput):
    """Optional explicit native peers; omission retains automatic selection."""

    peers: tuple[Annotated[str, Field(min_length=1, max_length=40)], ...] | None = (
        Field(
            default=None,
            min_length=3,
            max_length=10,
            description="可选的 3–10 家同上市市场同行；不得重复或包含目标公司，省略时保留原生自动选择。",
        )
    )

    @model_validator(mode="after")
    def validate_peers(self) -> "NativePeerComparisonInput":
        """Normalize explicit symbols and reject invalid sets before resources."""

        if self.peers is not None:
            self.ticker, self.peers = normalize_native_peer_request(
                self.ticker, self.peers
            )
        return self


class FinancialAnalysisInput(TickerInput):
    """Choose the financial method explicitly; unsupported methods are rejected."""

    analysis: Literal[
        "auto",
        "financial_statements",
        "equity_research_report",
        "valuation_analysis",
        "peer_comparison",
        "earnings_analysis",
        "investment_committee_memo",
        "buyout_analysis",
        "dividend_valuation",
    ] = "auto"
    market: Literal["auto", "CN", "US"] = "auto"
    report_date: date | None = None
    include_market_data: bool = Field(
        default=False,
        description="为 A 股三表分析附带未复权收盘价、披露股本和中国十年国债收益率；不执行估值。",
    )
    market_date: date | None = Field(
        default=None,
        description="市场数据截面日期，与 report_date 独立；省略时使用服务器的中国日历日期。",
    )
    peers: tuple[Annotated[str, Field(min_length=1, max_length=40)], ...] | None = (
        Field(
            default=None,
            max_length=10,
            description="仅用于 peer_comparison：中国 A 股为 1–5 家明确同行并须提供 report_date；原生其他市场可选 3–10 家同上市市场同行，省略时自动选择。",
        )
    )

    @model_validator(mode="after")
    def validate_market_context(self) -> "FinancialAnalysisInput":
        """Require an explicit market-data request for an optional market date."""

        if self.market_date is not None and not self.include_market_data:
            raise ValueError("market_date requires include_market_data")
        if self.market_date is not None and self.market_date < date(1990, 1, 1):
            raise ValueError("Market date must be in or after 1990")
        if self.peers is not None:
            if self.analysis != "peer_comparison":
                raise ValueError("peers requires peer_comparison")
            if self.market == "CN" or (
                self.market == "auto" and _is_chinese_symbol(self.ticker)
            ):
                if not 1 <= len(self.peers) <= 5:
                    raise ValueError("Chinese peer comparison requires 1–5 peers")
            else:
                self.ticker, self.peers = normalize_native_peer_request(
                    self.ticker, self.peers
                )
                if self.market == "US" and "." in self.ticker:
                    raise ValueError("The requested security is not a US listing")
        return self

    @field_validator("report_date")
    @classmethod
    def validate_report_date(cls, value: date | None) -> date | None:
        """Reject non-quarter report dates before making provider requests."""

        if value and value.year < 1900:
            raise ValueError("Report year must be at least 1900")
        if value and (value.month, value.day) not in (
            (3, 31),
            (6, 30),
            (9, 30),
            (12, 31),
        ):
            raise ValueError("Report date must be a quarter end")
        return value


ResourceFactory = Callable[
    [ExecutionContext], AbstractAsyncContextManager[FinRobotResources]
]


def _is_chinese_symbol(ticker: str) -> bool:
    return bool(
        re.fullmatch(r"(?:(?:SH|SZ|BJ))?\d{6}(?:\.[A-Z]+)?", ticker.strip().upper())
    )


def register_financial_capabilities(
    service: FinRobotCapabilityService | None,
    resources: ResourceFactory | None,
    *,
    china: ChinaFinancialService | None = None,
) -> tuple[CapabilityRegistration, ...]:
    """Expose the seven real pipelines and a method-selecting financial entry point.

    Financial warnings are preserved as partial results. Numerical analysis is
    returned as structured data rather than being reconstructed by the Agent.
    Native artifact persistence is disabled unless supplied by the resource host.
    Chinese statement analysis uses its own provider and CNY contracts; it never
    enters the native US valuation defaults. Existing native default behavior is
    preserved for non-Chinese symbols. Native method names remain available only
    when both native service and resource factory are configured.
    """

    if (service is None) != (resources is None) or (service is None and china is None):
        raise ValueError("Configure a complete native or Chinese financial backend")

    async def run(capability, request, context):
        if _is_chinese_symbol(request.ticker):
            raise CapabilityError(
                "invalid_input",
                "Use financial_analysis for mainland A-share statements",
            )
        if service is None or resources is None:
            raise CapabilityError(
                "not_configured", "Native financial analysis is not configured"
            )
        async with resources(context) as native:
            peer_options = (
                {"peers": request.peers}
                if getattr(request, "peers", None) is not None
                else {}
            )
            result = await service.execute(
                capability,
                ticker=request.ticker,
                deps=native.deps,
                agents=native.agents,
                **peer_options,
            )
        data = TypeAdapter(dict[str, object]).dump_python(
            dict(result.structured_data),
            mode="json",
        )
        warnings = tuple(
            dict.fromkeys(
                (*result.warnings, *financial_result_warnings(result.capability, data))
            )
        )
        if not result.summary.strip():
            warnings = (*warnings, "Financial pipeline returned no report text.")
        return CapabilityOutput(
            summary=result.summary,
            evidence=build_financial_evidence(
                result.capability,
                result.ticker,
                data,
                context.run_id,
                warnings=warnings,
            ),
            structured_data={
                "analysis": result.capability,
                "ticker": result.ticker,
                "data": data,
                "artifact_id": result.artifact_id,
            },
            warnings=warnings,
            status="partial" if warnings else "success",
        )

    async def financial_analysis(
        request: FinancialAnalysisInput, context: ExecutionContext
    ) -> CapabilityOutput:
        chinese_symbol = _is_chinese_symbol(request.ticker)
        if request.market == "CN" or (request.market == "auto" and chinese_symbol):
            security = ChinaSecurity.parse(request.ticker)
            if request.analysis not in (
                "auto",
                "financial_statements",
                "peer_comparison",
            ):
                raise CapabilityError(
                    "invalid_input",
                    "This Chinese market entry supports financial_statements and peer_comparison; valuation methods require a separate configured market model",
                )
            if china is None:
                raise CapabilityError(
                    "not_configured", "Chinese financial data service is not configured"
                )
            if request.analysis == "peer_comparison":
                if (
                    not request.peers
                    or request.report_date is None
                    or request.include_market_data
                ):
                    raise CapabilityError(
                        "invalid_input",
                        "Chinese peer statements require peers and report_date; market data is not included",
                    )
                return await compare_china_peers(
                    china, security.ticker, request.peers, request.report_date, context
                )
            return await china.analyze(
                security.ticker,
                context,
                report_date=request.report_date,
                include_market_data=request.include_market_data,
                market_date=request.market_date,
            )
        if request.market == "US" and chinese_symbol:
            raise CapabilityError(
                "invalid_input", "The requested security belongs to the Chinese market"
            )
        if (
            request.analysis == "financial_statements"
            or request.report_date is not None
            or request.include_market_data
        ):
            raise CapabilityError(
                "invalid_input",
                "Report-period statement analysis requires a mainland A-share security",
            )
        return await run(
            "equity_research_report"
            if request.analysis == "auto"
            else request.analysis,
            request,
            context,
        )

    def register_method(definition):
        input_model = (
            NativePeerComparisonInput
            if definition.name == "peer_comparison"
            else TickerInput
        )

        async def analyze(
            request: TickerInput, context: ExecutionContext
        ) -> CapabilityOutput:
            return await run(definition.name, request, context)

        return CapabilityRegistration(
            definition.name, definition.description, input_model, analyze
        )

    return (
        CapabilityRegistration(
            "financial_analysis",
            "中国A股：财务三表、同比和指定同行的同期间报表比较；同行比较需 analysis=peer_comparison、peers 和 report_date，不执行估值。其他市场调用原生财务流水线。",
            FinancialAnalysisInput,
            financial_analysis,
        ),
        *(
            register_method(item)
            for item in FINROBOT_CAPABILITIES
            if service is not None
        ),
    )
