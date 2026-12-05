"""Analyze explicitly identified local consolidated statements with existing financial operators."""

import json
from datetime import date
from typing import Literal
from uuid import uuid4

from pydantic import Field, model_validator

from agentic_rag.capabilities.contracts import (
    CapabilityError,
    CapabilityInput,
    CapabilityRegistration,
)
from agentic_rag.capabilities.finance import FinancialAnalysisInput
from agentic_rag.contracts import Evidence
from agentic_rag.financial_data.china import normalize_statements
from agentic_rag.financial_data.china_analysis import analyze_china_statements


def _unique_object(pairs):
    """Reject duplicate statement keys instead of silently discarding an amount."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate statement field")
        result[key] = value
    return result


def _reject_nonfinite(_value):
    """Require standard finite JSON numbers; missing amounts must use null."""
    raise ValueError("Nonfinite statement amount")


class LocalFinancialInput(CapabilityInput):
    """Choose one published local report or retain the existing security-based input.

    The local format declares company, currency, units and consolidated report
    periods. It never maps arbitrary database amounts to financial statements.
    """

    document_version_id: str | None = Field(
        default=None, pattern=r"^docver_[a-f0-9]{32}$"
    )
    ticker: str | None = Field(default=None, min_length=1, max_length=40)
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
    include_market_data: bool = False
    market_date: date | None = None
    peers: tuple[str, ...] | None = Field(default=None, max_length=10)

    @model_validator(mode="after")
    def validate_route(self):
        """Reject ambiguous sources and market/valuation requests for local reports."""
        if self.document_version_id:
            if (
                self.ticker
                or self.analysis not in {"auto", "financial_statements"}
                or self.market != "auto"
                or self.include_market_data
                or self.market_date
                or self.peers
            ):
                raise ValueError(
                    "Local statements cannot replace market data or valuation inputs"
                )
        else:
            FinancialAnalysisInput.model_validate(self.legacy_arguments())
        return self

    def legacy_arguments(self):
        """Retain validation and semantics of the pre-existing securities entry point."""
        return self.model_dump(exclude={"document_version_id"}, exclude_none=True)


def register_local_financial_analysis(research, legacy=None):
    """Add the document route, preserving a configured native financial handler."""

    async def analyze(request, context):
        if not request.document_version_id:
            if legacy is None:
                raise CapabilityError(
                    "not_configured",
                    "Market financial data is not configured; select a published local statement report",
                )
            return await legacy.handler(
                legacy.input_model.model_validate(request.legacy_arguments()), context
            )
        try:
            version = research.data.get_chat_reference(
                context.principal, request.document_version_id
            )
        except (KeyError, PermissionError) as error:
            raise CapabilityError(
                "access_denied", "Selected statement report is unavailable"
            ) from error
        if len(version.cleaned_text) > 128000:
            raise CapabilityError(
                "input_limit", "Statement report exceeds the supported size"
            )
        try:
            report = json.loads(
                version.cleaned_text,
                object_pairs_hook=_unique_object,
                parse_constant=_reject_nonfinite,
            )
            if (
                not isinstance(report, dict)
                or report.get("schema") != "nex.local-financial-statements.v1"
            ):
                raise ValueError("Unsupported report format")
            company = report["company"]
            if (
                not isinstance(company, str)
                or not company.strip()
                or len(company) > 200
            ):
                raise ValueError("Invalid company")
            if (
                report.get("currency") != "CNY"
                or report.get("amount_unit") not in {"yuan", "元"}
                or report.get("reporting_basis") != "consolidated"
            ):
                raise ValueError(
                    "Explicit consolidated CNY/yuan statements are required"
                )
            rows = report["statements"]
            if (
                not isinstance(rows, dict)
                or set(rows) != {"income", "balance", "cashflow"}
                or any(
                    not isinstance(items, list)
                    or not 1 <= len(items) <= 20
                    or any(not isinstance(row, dict) for row in items)
                    for items in rows.values()
                )
            ):
                raise ValueError("Three bounded statement tables are required")
            statements = normalize_statements(rows)
            period, metrics, warnings = analyze_china_statements(
                statements, request.report_date
            )
        except (ValueError, TypeError, KeyError) as error:
            raise CapabilityError(
                "invalid_report",
                "Local report must use the explicit consolidated statement schema; arbitrary amounts are not financial statements",
            ) from error
        identifier = uuid4().hex
        source_id = f"local-report:{identifier}:source"
        source = Evidence(
            source_id,
            version.name,
            version.cleaned_text,
            metadata={
                "kind": "source_data",
                "document_version_id": version.id,
                "version": version.version,
                "source_id": version.source_id,
                "company": company,
                "synthetic": report.get("synthetic") is True,
            },
        )
        selected = {
            kind: {
                "period_end": period.isoformat(),
                "currency": item.currency,
                "period_basis": item.period_basis,
                "values": dict(item.values),
            }
            for kind, periods in statements.items()
            for item in [periods[period]]
        }
        computed = {
            "company": company,
            "report_date": period.isoformat(),
            "currency": "CNY",
            "amount_unit": "yuan",
            "reporting_basis": "consolidated",
            "statements": selected,
            "metrics": metrics,
            "source_evidence_ids": [source_id],
            "synthetic": report.get("synthetic") is True,
        }
        evidence = (
            source,
            Evidence(
                f"local-report:{identifier}:metrics",
                f"{company} {period} calculated statement metrics",
                json.dumps(computed, ensure_ascii=False, allow_nan=False),
                metadata={
                    "kind": "computed_result",
                    "source_evidence_ids": [source_id],
                    "calculation_method": "normalize_statements/analyze_china_statements; FinRobot calculate_cagr",
                },
            ),
        )
        if report.get("synthetic") is True:
            warning = "This report is explicitly marked SYNTHETIC QA data, not a real issuer or investment result."
            # A fixture label is provenance, not evidence that calculations are incomplete.
            boundary = (warning,)
        else:
            boundary = ()
        result = await research.summarize(
            "用简体中文写一份简洁完整的财务综合，正文目标600-900字，最多900字（证据引用ID不计入）；资料不足时可更短，不为凑字数添加内容。"
            "只写四个紧凑段落：1. 公司、报告期、合并口径、币种和金额单位及来源版本；"
            "2. 用一组紧凑句子列出computed metrics中全部非空指标，准确区分比例、倍数、金额、同比和CAGR，并简要解释；"
            "3. 给出两至三个有依据的财务观察和风险；4. 列明缺失的比较期、市场或估值资料及结论边界。"
            "不要重新抄录三张报表，不要长表格，不重复同一数字或来源原文；引用最相关的来源与计算证据即可。"
            "在预算内先完成全部四段，以完整句子结尾。Use computed metrics exactly. "
            "Do not perform valuation or invent market prices. " + " ".join(boundary),
            context.principal,
            evidence,
            warnings,
            structured={
                "analysis": "financial_statements",
                "source_mode": "published_local_report",
                **computed,
                "provenance_notes": list(boundary),
            },
        )
        return result

    return CapabilityRegistration(
        "financial_analysis",
        "分析已发布的本地完整合并财务三表（document_version_id），或沿用已配置证券数据流水线（ticker）。保留来源、期间、币种及缺口，不把任意金额表当财报。",
        LocalFinancialInput,
        analyze,
    )
