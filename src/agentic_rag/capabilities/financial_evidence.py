"""Citable snapshots of native computation, explicitly distinct from source quotes."""

import json
import math
from collections.abc import Mapping
from typing import Any
from uuid import uuid4

from agentic_rag.contracts import Evidence

PRIMARY_RESULTS = {
    "equity_research_report": "thesis",
    "valuation_analysis": "dcf_calc",
    "peer_comparison": "statistical_bench",
    "earnings_analysis": "earnings_data",
    "investment_committee_memo": "financial_analysis",
    "buyout_analysis": "lbo_calculation",
    "dividend_valuation": "ddm_calc",
}


def build_financial_evidence(
    capability: str,
    ticker: str,
    data: Mapping[str, Any],
    run_id: str,
    *,
    warnings: tuple[str, ...] = (),
) -> tuple[Evidence, ...]:
    """Project native output values into a compact, uniquely identified snapshot.

    The snapshot cites a calculation, not an original filing or provider page.
    It preserves values without rounding or recomputation. Full structured data
    remains in the capability result. Missing calculations yield no evidence.
    """

    step = PRIMARY_RESULTS.get(capability)
    result = data.get(step) if step else None
    if not isinstance(result, Mapping) or not result:
        return ()
    if capability == "earnings_analysis" and not result.get("surprises"):
        return ()
    if capability == "peer_comparison" and not isinstance(result.get("peers"), list):
        return ()
    snapshot = _scalar_fields(result)
    for name, item in result.items():
        if isinstance(item, Mapping):
            nested = _scalar_fields(item)
            if nested:
                snapshot[name] = nested
    if capability == "earnings_analysis":
        snapshot["observed_quarters"] = len(result["surprises"])
    if capability == "peer_comparison":
        peers = result.get("peers", [])
        if not peers:
            return ()
        snapshot["observed_peers"] = len(peers)
        snapshot["peer_tickers"] = [
            item["ticker"]
            for item in peers
            if isinstance(item, Mapping) and "ticker" in item
        ]
    if not snapshot:
        return ()
    sources = []
    _collect_sources(data, sources)
    return (
        Evidence(
            id=f"finance:{uuid4().hex}",
            title=f"{ticker} 财务分析计算快照（{capability}）",
            content=json.dumps(
                {
                    "analysis": capability,
                    "ticker": ticker,
                    "selected_result_fields": snapshot,
                },
                ensure_ascii=False,
                allow_nan=False,
            ),
            metadata={
                "kind": "computed_result",
                "provider": "finrobot",
                "run_id": run_id,
                "native_step": step,
                "projection": "scalar_fields_and_one_nested_level",
                "reported_input_sources": sources,
                "status": "partial" if warnings else "success",
                "warnings": list(warnings),
            },
        ),
    )


def _scalar_fields(value: Mapping[str, Any]) -> dict[str, Any]:
    # Omit large narrative, arrays and sensitivity grids from the citation view.
    # The complete calculation remains in structured_data; values are not clipped.
    return {
        key: item
        for key, item in value.items()
        if item is None
        or isinstance(item, (bool, int))
        or (isinstance(item, float) and math.isfinite(item))
        or (isinstance(item, str) and len(item) <= 2000)
    }


def _collect_sources(value: Any, sources: list[dict[str, Any]]) -> None:
    if isinstance(value, Mapping):
        if isinstance(value.get("data_source"), str):
            source = {
                key: value[key]
                for key in (
                    "data_source",
                    "ticker",
                    "timestamp",
                    "fiscal_period_end",
                    "reporting_currency",
                    "quote_currency",
                )
                if key in value
            }
            if source not in sources:
                sources.append(source)
        for item in value.values():
            _collect_sources(item, sources)
    elif isinstance(value, list):
        for item in value:
            _collect_sources(item, sources)
