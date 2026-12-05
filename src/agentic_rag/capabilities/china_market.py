"""Citable Chinese market inputs shared by financial analyses and future models."""

import json
from datetime import date, timedelta
from typing import Protocol
from urllib.parse import urlencode

from agentic_rag.capabilities.contracts import ExecutionContext
from agentic_rag.contracts import Evidence
from agentic_rag.financial_data.china import ChinaSecurity
from agentic_rag.financial_data.china_market import normalize_china_market
from agentic_rag.providers.china_finance import ChinaMarketBatch


class ChinaMarketSource(Protocol):
    """Data port; source selection and API credentials remain deployment-owned."""

    async def market_data(self, symbol: str, as_of: date) -> ChinaMarketBatch:
        """Return bounded price, capital and treasury data without invented values."""


async def build_market_context(
    source: ChinaMarketSource,
    ticker: str,
    as_of: date,
    context: ExecutionContext,
    identifier: str,
) -> tuple[dict, tuple[Evidence, ...]]:
    """Return dated CNY inputs with three original-source snapshots.

    These are observations, not a DCF, WACC or return forecast. Raises sanitized
    CapabilityError on unusable sources; the enclosing service decides whether
    an optional market-data failure degrades its otherwise valid statements.
    """

    security = ChinaSecurity.parse(ticker)
    batch = await source.market_data(security.ticker, as_of)
    snapshot = normalize_china_market(security.ticker, batch, as_of)
    values = {
        "quote": {
            "date": snapshot.price_date.isoformat(),
            "close": snapshot.closing_price_cny,
            "unit": "CNY/share",
            "adjustment": "unadjusted",
        },
        "capital": {
            "effective_date": snapshot.capital_effective_date.isoformat(),
            "announcement_date": snapshot.capital_announcement_date.isoformat(),
            "shares": snapshot.shares_outstanding,
            "unit": "shares",
            "source_value_wan_shares": snapshot.source_rows["capital"]["总股本"],
        },
        "treasury": {
            "date": snapshot.treasury_date.isoformat(),
            "curve": "中债国债收益率曲线",
            "tenor_years": 10,
            "rate": snapshot.treasury_10y_rate,
            "unit": "decimal",
            "source_percent": snapshot.source_rows["treasury"]["10年"],
        },
    }
    urls = {
        "quote": "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get?"
        + urlencode(
            {
                "param": f"{security.sina_symbol},day,{snapshot.price_date.year}-01-01,{snapshot.price_date.year + 1}-12-31,640,"
            }
        ),
        "capital": "https://webapi.cninfo.com.cn/api/stock/p_stock2215?"
        + urlencode(
            {"scode": security.code, "sdate": "1990-01-01", "edate": as_of.isoformat()}
        ),
        "treasury": "https://yield.chinabond.com.cn/cbweb-pbc-web/pbc/historyQuery?"
        + urlencode(
            {
                "startDate": (as_of - timedelta(days=14)).isoformat(),
                "endDate": as_of.isoformat(),
                "gjqx": "0",
                "qxId": "ycqx",
                "locale": "cn_ZH",
            }
        ),
    }
    evidence = tuple(
        Evidence(
            id=f"cn-finance:{identifier}:market-{kind}",
            title=f"{security.ticker} {as_of} 市场输入 {kind}",
            content=json.dumps(value, ensure_ascii=False, allow_nan=False),
            source_url=urls[kind],
            metadata={
                "kind": "source_data",
                "purpose": "market_context",
                "provider": {
                    "quote": "akshare_tencent",
                    "capital": "akshare_cninfo",
                    "treasury": "akshare_chinabond",
                }[kind],
                "fetched_at": batch.fetched_at.isoformat(),
                "run_id": context.run_id,
            },
        )
        for kind, value in values.items()
    )
    return {
        "requested_date": as_of.isoformat(),
        "currency": "CNY",
        **values,
        "source_evidence_ids": [item.id for item in evidence],
    }, evidence
