"""Same-period A-share financial comparisons over the existing statement service."""

import json
from datetime import date
from statistics import median
from typing import Protocol
from uuid import uuid4

from agentic_rag.capabilities.contracts import (
    CapabilityError,
    CapabilityOutput,
    ExecutionContext,
)
from agentic_rag.contracts import Evidence
from agentic_rag.financial_data.china import ChinaSecurity


class ChinaStatementAnalyzer(Protocol):
    """Reuse statement analysis, source evidence and FinRobot growth calculations."""

    async def analyze(
        self, ticker: str, context: ExecutionContext, *, report_date: date
    ) -> CapabilityOutput:
        """Analyze the exact consolidated report period or raise CapabilityError."""


async def compare_china_peers(
    analyzer: ChinaStatementAnalyzer,
    ticker: str,
    peers: tuple[str, ...],
    report_date: date,
    context: ExecutionContext,
) -> CapabilityOutput:
    """Compare an explicit peer set without inventing candidates or valuation.

    All symbols are validated before any I/O. The target must be available;
    unavailable peers retain a safe error code and make the result partial.
    Requests are sequential with no automatic retries. Median samples exclude
    the target and missing values, retaining each metric's exact contributors.
    A caller-selected peer is not an independently verified industry peer.
    """

    target = ChinaSecurity.parse(ticker).ticker
    companies = tuple(ChinaSecurity.parse(item).ticker for item in peers)
    if not 1 <= len(companies) <= 5 or len({target, *companies}) != len(companies) + 1:
        raise CapabilityError(
            "invalid_input",
            "Use one to five distinct A-share peers excluding the target",
        )
    if report_date.year < 1900 or (report_date.month, report_date.day) not in (
        (3, 31),
        (6, 30),
        (9, 30),
        (12, 31),
    ):
        raise CapabilityError("invalid_input", "A quarter-end report date is required")
    rows, evidence, warnings = [], [], []
    for symbol in (target, *companies):
        try:
            result = await analyzer.analyze(symbol, context, report_date=report_date)
        except CapabilityError as exc:
            if symbol == target:
                raise
            rows.append(
                {"ticker": symbol, "status": "unavailable", "error_code": exc.code}
            )
            warnings.append(
                f"Peer {symbol} is unavailable for the requested period ({exc.code})."
            )
            continue
        data = result.structured_data
        statements = data["statements"]
        # The existing statement service owns period, currency and basis validation.
        if data["report_date"] != report_date.isoformat() or data["currency"] != "CNY":
            raise CapabilityError(
                "invalid_response",
                "Comparison report period or currency does not match",
            )
        rows.append(
            {
                "ticker": symbol,
                "status": result.status,
                "revenue": statements["income"]["values"]["revenue"],
                "net_profit": statements["income"]["values"]["net_profit"],
                "parent_net_profit": statements["income"]["values"][
                    "parent_net_profit"
                ],
                "total_assets": statements["balance"]["values"]["total_assets"],
                "operating_cash_flow": statements["cashflow"]["values"][
                    "operating_cash_flow"
                ],
                "metrics": dict(data["metrics"]),
                "evidence_ids": [item.id for item in result.evidence],
            }
        )
        evidence.extend(result.evidence)
        if result.status == "partial":
            warnings.append(f"Financial data for {symbol} is partial.")
        warnings.extend(f"{symbol}: {item}" for item in result.warnings)
    benchmarks = {}
    for metric, target_value in rows[0]["metrics"].items():
        samples = [
            (row["ticker"], row["metrics"][metric])
            for row in rows[1:]
            if "metrics" in row and row["metrics"][metric] is not None
        ]
        value = median(amount for _, amount in samples) if samples else None
        benchmarks[metric] = {
            "peer_median": value,
            "peer_sample_size": len(samples),
            "contributing_tickers": [symbol for symbol, _ in samples],
            "target_minus_peer_median": target_value - value
            if target_value is not None and value is not None
            else None,
        }
        if len(samples) != len(companies):
            warnings.append(
                f"Peer sample for {metric}: {len(samples)}/{len(companies)}."
            )
    evidence.append(
        Evidence(
            id=f"cn-peers:{uuid4().hex}:benchmarks",
            title=f"{target} {report_date} 人民币同行报表指标比较",
            content=json.dumps(
                {
                    "benchmarks": benchmarks,
                    "ratio_unit": "decimal",
                    "operating_cash_after_capex_unit": "CNY",
                    "peer_selection": "caller_selected",
                },
                ensure_ascii=False,
                allow_nan=False,
            ),
            metadata={
                "kind": "computed_result",
                "run_id": context.run_id,
                "source_evidence_ids": [item.id for item in evidence],
            },
        )
    )
    completed = sum("metrics" in row for row in rows[1:])
    return CapabilityOutput(
        summary=f"{target} 与 {len(companies)} 家指定 A 股公司按 {report_date} 人民币合并报表比较；"
        f"取得 {completed} 家同行数据。同行由调用方选择，未独立验证行业归属；本次不执行同行估值。",
        evidence=tuple(evidence),
        warnings=tuple(dict.fromkeys(warnings)),
        status="partial" if warnings else "success",
        structured_data={
            "analysis": "peer_comparison",
            "comparison_basis": "consolidated_statements",
            "market": "CN",
            "ticker": target,
            "report_date": report_date.isoformat(),
            "currency": "CNY",
            "amount_unit": "元",
            "peer_selection": "caller_selected",
            "companies": rows,
            "benchmarks": benchmarks,
        },
    )
