"""Read A-share statements through AKTools without importing AKShare in the API."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import httpx

from agentic_rag.capabilities.contracts import CapabilityError

STATEMENT_NAMES = {
    "income": "利润表",
    "balance": "资产负债表",
    "cashflow": "现金流量表",
}


@dataclass(frozen=True, slots=True)
class ChinaStatementBatch:
    """Unmodified source rows plus the time of retrieval, distinct from period end."""

    rows: dict[str, list[dict[str, Any]]]
    fetched_at: datetime
    source: str = "akshare_sina"


@dataclass(frozen=True, slots=True)
class ChinaMarketBatch:
    """Raw closing prices, capital changes and China treasury curves, with fetch time."""

    rows: dict[str, list[dict[str, Any]]]
    fetched_at: datetime


class AktoolsFinancialClient:
    """Call named financial APIs on a trusted deployment endpoint.

    The source is public market data; platform authentication stays at the
    capability boundary. An optional AKTools bearer token is host-owned. Calls
    are sequential and never automatically retried, limiting upstream bursts.
    Response size is bounded before JSON decoding. No local data SDK or model
    weights load. Close this client at runtime shutdown.
    """

    def __init__(
        self,
        base_url: str,
        *,
        token: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        parsed = urlsplit(base_url)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or any((parsed.username, parsed.password, parsed.query, parsed.fragment))
        ):
            raise ValueError("Invalid AKTools service URL")
        self._url = f"{base_url.rstrip('/')}/api/public"
        self._headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(timeout=30, follow_redirects=False)

    async def close(self) -> None:
        """Close the owned HTTP pool; leave an injected client open."""

        if self._owns_client:
            await self._client.aclose()

    async def statements(self, symbol: str) -> ChinaStatementBatch:
        """Fetch all three tables for a validated Sina symbol such as sh600519.

        Raises sanitized CapabilityError for access, network or schema failures.
        Empty tables are retained for the normalization layer to assess.
        """

        from agentic_rag.financial_data.china import ChinaSecurity

        security = ChinaSecurity.parse(symbol)
        rows = {}
        for kind, indicator in STATEMENT_NAMES.items():
            rows[kind] = await self._read_rows(
                "stock_financial_report_sina",
                {"symbol": security.sina_symbol, "indicator": indicator},
            )
        return ChinaStatementBatch(rows, datetime.now(UTC))

    async def market_data(self, symbol: str, as_of: date) -> ChinaMarketBatch:
        """Fetch unadjusted daily closes, announced share capital and China rates.

        This is a bounded single-security request, not a full-market scan.
        No Eastmoney or Xueqiu fallback is attempted. Quote/curve windows cover
        fourteen calendar days. Capital history begins in 1990; normalization
        must still exclude records announced after the selected quote date.
        All requests use the same sanitized error and response-size boundary.
        """

        from agentic_rag.financial_data.china import ChinaSecurity

        security = ChinaSecurity.parse(symbol)
        if as_of < date(1990, 1, 1):
            raise CapabilityError(
                "invalid_input", "Market date must be in or after 1990"
            )
        start, end = (
            (as_of - timedelta(days=14)).strftime("%Y%m%d"),
            as_of.strftime("%Y%m%d"),
        )
        rows = {}
        rows["quotes"] = await self._read_rows(
            "stock_zh_a_hist_tx",
            {
                "symbol": security.sina_symbol,
                "start_date": start,
                "end_date": end,
                "adjust": "",
            },
        )
        rows["capital"] = await self._read_rows(
            "stock_share_change_cninfo",
            {"symbol": security.code, "start_date": "19900101", "end_date": end},
        )
        rows["yields"] = await self._read_rows(
            "bond_china_yield",
            {"start_date": start, "end_date": end},
        )
        return ChinaMarketBatch(rows, datetime.now(UTC))

    async def _read_rows(
        self, api: str, params: dict[str, str]
    ) -> list[dict[str, Any]]:
        """Read one host-selected API without retries or raw error propagation."""

        try:
            async with self._client.stream(
                "GET",
                f"{self._url}/{api}",
                params=params,
                headers=self._headers,
            ) as response:
                if response.status_code in (401, 403):
                    raise CapabilityError(
                        "upstream_access_denied", "Financial data access was denied"
                    )
                if response.status_code != 200:
                    raise CapabilityError(
                        "upstream_error", "Financial statements are unavailable"
                    )
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > 4 * 1024 * 1024:
                        raise CapabilityError(
                            "invalid_response",
                            "Financial data response exceeds size limit",
                        )
                payload = httpx.Response(200, content=bytes(body)).json()
        except httpx.TimeoutException as exc:
            raise CapabilityError(
                "upstream_timeout", "Financial data request timed out"
            ) from exc
        except httpx.HTTPError as exc:
            raise CapabilityError(
                "upstream_unavailable", "Financial data service is unavailable"
            ) from exc
        except ValueError as exc:
            raise CapabilityError(
                "invalid_response", "Financial data response is invalid"
            ) from exc
        if (
            not isinstance(payload, list)
            or len(payload) > 2000
            or any(not isinstance(item, dict) for item in payload)
        ):
            raise CapabilityError(
                "invalid_response", "Financial statement rows are invalid"
            )
        return payload
