"""Probe real A-share statements through an AKTools HTTP service, without FMP.

Read one JSON line from stdin: base_url and optional token. Use --ticker for a
mainland A-share code. Print only source/period metadata and coverage checks,
never credentials or raw rows. This checks data access, not financial advice.
"""

import argparse
import asyncio
import json
import sys

from agentic_rag.financial_data.china import ChinaSecurity, normalize_statements
from agentic_rag.providers.china_finance import AktoolsFinancialClient


async def verify(config: dict, ticker: str) -> dict:
    """Require three same-period consolidated CNY tables with key source values."""

    security = ChinaSecurity.parse(ticker)
    client = AktoolsFinancialClient(config["base_url"], token=config.get("token"))
    try:
        batch = await client.statements(security.sina_symbol)
    finally:
        await client.close()
    statements = normalize_statements(batch.rows)
    common = set.intersection(*(set(periods) for periods in statements.values()))
    period = max(common) if common else None
    selected = {kind: periods.get(period) for kind, periods in statements.items()}
    required = {
        "income": "revenue",
        "balance": "total_assets",
        "cashflow": "operating_cash_flow",
    }
    checks = {
        "three_common_period_statements": period is not None,
        "source_values_present": all(
            selected[kind] is not None and selected[kind].values[field] is not None
            for kind, field in required.items()
        ),
        "cny_consolidated": bool(period)
        and all(item.currency == "CNY" for item in selected.values()),
    }
    return {
        "passed": all(checks.values()),
        "scope": "real_china_statement_api",
        "ticker": security.ticker,
        "source": batch.source,
        "fetched_at": batch.fetched_at.isoformat(),
        "period_end": period.isoformat() if period else None,
        "period_bases": {
            kind: item.period_basis if item else None for kind, item in selected.items()
        },
        "rows": {kind: len(rows) for kind, rows in batch.rows.items()},
        "checks": checks,
        "fmp_or_sec_required": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ticker", default="600519.SH")
    arguments = parser.parse_args()
    try:
        report = asyncio.run(verify(json.loads(sys.stdin.readline()), arguments.ticker))
    except Exception as exc:  # noqa: BLE001 - never print provider errors or credentials
        report = {"passed": False, "error_type": type(exc).__name__}
    print(json.dumps(report))
    raise SystemExit(0 if report["passed"] else 1)
