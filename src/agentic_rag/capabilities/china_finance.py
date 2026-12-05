"""Citable A-share statement analysis, separate from US-oriented pipelines."""

import json
from datetime import UTC, date, datetime, timedelta
from typing import Protocol
from urllib.parse import urlencode
from uuid import uuid4

from agentic_rag.capabilities.china_market import (
    ChinaMarketSource,
    build_market_context,
)
from agentic_rag.capabilities.contracts import (
    CapabilityError,
    CapabilityOutput,
    ExecutionContext,
)
from agentic_rag.contracts import Evidence
from agentic_rag.financial_data.china import FIELDS, ChinaSecurity, normalize_statements
from agentic_rag.financial_data.china_analysis import analyze_china_statements
from agentic_rag.providers.china_finance import STATEMENT_NAMES, ChinaStatementBatch


class ChinaFinancialSource(ChinaMarketSource, Protocol):
    """Data port for a replaceable A-share financial provider."""

    async def statements(self, symbol: str) -> ChinaStatementBatch:
        """Return source rows and retrieval metadata for three statements."""

    async def close(self) -> None:
        """Release provider-owned connections."""


class ChinaFinancialService:
    """Combine source data, deterministic calculations and explicit source evidence.

    The provider only receives a public security code. Trusted caller identity
    and run_id remain in the platform execution boundary. Monetary amounts stay
    in CNY/yuan; EPS is yuan/share. This is financial-statement analysis, not an
    unconfigured valuation or an unverified investment recommendation.
    """

    def __init__(self, source: ChinaFinancialSource) -> None:
        self._source = source

    async def close(self) -> None:
        """Close the financial data source at host shutdown."""

        await self._source.close()

    async def analyze(
        self,
        ticker: str,
        context: ExecutionContext,
        *,
        report_date: date | None = None,
        include_market_data: bool = False,
        market_date: date | None = None,
    ) -> CapabilityOutput:
        """Analyze one exact requested or latest common consolidated report period.

        Returns partial for missing core amounts or incomplete comparison data.
        Unavailable periods and incompatible source data raise CapabilityError.
        No fallback to another market, currency, report basis or requested period.
        """

        security = ChinaSecurity.parse(ticker)
        batch = await self._source.statements(security.sina_symbol)
        statements = normalize_statements(batch.rows)
        period, metrics, warnings = analyze_china_statements(statements, report_date)
        selected = {kind: periods[period] for kind, periods in statements.items()}
        identifier = uuid4().hex
        evidence = []
        snapshots = {}
        comparison_income = {}
        source_ids = {}
        sources = [(kind, kind, statement) for kind, statement in selected.items()]
        for label, years, used in (
            (
                "prior_income",
                1,
                metrics["revenue_growth_yoy"] is not None
                or metrics["net_profit_growth_yoy"] is not None,
            ),
            ("cagr_base_income", 3, metrics["revenue_cagr_3y_same_period"] is not None),
        ):
            historical = statements["income"].get(
                period.replace(year=period.year - years)
            )
            if used and historical is not None:
                sources.append((label, "income", historical))
        for label, kind, statement in sources:
            snapshot = {
                "period_end": statement.period_end.isoformat(),
                "currency": statement.currency,
                "amount_unit": "元",
                "period_basis": statement.period_basis,
                "reporting_basis": "consolidated",
                "values": dict(statement.values),
                "field_units": {"eps_basic": "CNY/share"} if kind == "income" else {},
            }
            if label == kind:
                snapshots[kind] = snapshot
            else:
                comparison_income[statement.period_end.isoformat()] = snapshot
            source_ids[label] = f"cn-finance:{identifier}:{label}"
            source_url = (
                "https://quotes.sina.cn/cn/api/openapi.php/CompanyFinanceService.getFinanceReport2022?"
                + urlencode(
                    {
                        "paperCode": security.sina_symbol,
                        "source": {
                            "income": "lrb",
                            "balance": "fzb",
                            "cashflow": "llb",
                        }[kind],
                        "type": "0",
                        "page": "1",
                        "num": "1000",
                    }
                )
            )
            evidence.append(
                Evidence(
                    id=source_ids[label],
                    title=f"{security.ticker} {statement.period_end} 合并{STATEMENT_NAMES[kind]}（CNY）",
                    content=json.dumps(snapshot, ensure_ascii=False, allow_nan=False),
                    source_url=source_url,
                    metadata={
                        "kind": "source_data",
                        "purpose": "current_period"
                        if label == kind
                        else "comparison_period",
                        "provider": batch.source,
                        "run_id": context.run_id,
                        "fetched_at": batch.fetched_at.isoformat(),
                        "announcement_date": statement.announcement_date,
                        "source_updated_at": statement.updated_at,
                        "period_basis": statement.period_basis,
                        "reporting_basis": "consolidated",
                        "source_fields": FIELDS[kind],
                    },
                )
            )
        metric_sources = {
            "revenue_growth_yoy": ("income", "prior_income"),
            "net_profit_growth_yoy": ("income", "prior_income"),
            "gross_margin": ("income",),
            "net_margin": ("income",),
            "liabilities_to_assets": ("balance",),
            "current_ratio": ("balance",),
            "operating_cash_to_net_profit": ("cashflow", "income"),
            "operating_cash_after_capex": ("cashflow",),
            "revenue_cagr_3y_same_period": ("income", "cagr_base_income"),
        }
        metric_evidence_ids = {
            name: [source_ids[label] for label in labels]
            if metrics[name] is not None
            else []
            for name, labels in metric_sources.items()
        }
        evidence.append(
            Evidence(
                id=f"cn-finance:{identifier}:metrics",
                title=f"{security.ticker} {period} 财务指标计算快照",
                content=json.dumps(
                    {
                        "metrics": metrics,
                        "ratio_unit": "decimal",
                        "operating_cash_after_capex_unit": "CNY",
                        "comparison_basis": "same_period_prior_year_and_three_year_cagr",
                        "metric_source_evidence_ids": metric_evidence_ids,
                    },
                    ensure_ascii=False,
                    allow_nan=False,
                ),
                metadata={
                    "kind": "computed_result",
                    "source_evidence_ids": [item.id for item in evidence],
                    "run_id": context.run_id,
                    "growth_operator": "finrobot.calculate_cagr",
                },
            )
        )
        market = None
        if include_market_data:
            as_of = market_date or (datetime.now(UTC) + timedelta(hours=8)).date()
            try:
                market, market_evidence = await build_market_context(
                    self._source, security.ticker, as_of, context, identifier
                )
                evidence.extend(market_evidence)
            except CapabilityError as exc:
                warnings = (
                    *warnings,
                    f"Requested China market context is unavailable ({exc.code}).",
                )
        income = selected["income"].values
        basis = "全年" if period.month == 12 else "年初至报告期末累计"
        summary = f"{security.ticker}，报告期 {period}，合并报表，人民币元；利润与现金流为{basis}口径。"
        for title, field in (("营业收入", "revenue"), ("净利润", "net_profit")):
            value = income.get(field)
            summary += (
                f"{title}：{value:,.2f} 元。"
                if value is not None
                else f"{title}未取得。"
            )
        summary += "财务指标与来源见结构化结果；本次未执行估值或盈利预测。"
        return CapabilityOutput(
            summary=summary,
            evidence=tuple(evidence),
            structured_data={
                "analysis": "financial_statements",
                "market": "CN",
                "ticker": security.ticker,
                "report_date": period.isoformat(),
                "currency": "CNY",
                "amount_unit": "元",
                "statements": snapshots,
                "comparison_income_statements": comparison_income,
                "metrics": metrics,
                **({"market_context": market} if include_market_data else {}),
            },
            warnings=warnings,
            status="partial" if warnings else "success",
        )
