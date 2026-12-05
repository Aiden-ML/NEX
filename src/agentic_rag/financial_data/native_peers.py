"""Explicit native peer validation without capability or provider dependencies."""

import re
from collections.abc import Sequence


def normalize_native_peer_request(
    ticker: str, peers: Sequence[str]
) -> tuple[str, tuple[str, ...]]:
    """Validate an explicit same-listing-market native comparison before I/O.

    Reuse FinRobot's ticker and share-class normalization lazily so China-only
    registration does not import native modules. The native peer override
    accepts 3–10 distinct peers; reject self, duplicates and mainland securities
    rather than silently dropping them. Listing suffixes must match (bare
    symbols mean US). This checks syntax and market, not listing existence or
    comparability. Raises ValueError for invalid symbols/sets and TypeError for
    non-string symbols without opening providers or creating model resources.
    """

    from finrobot.engine.data.ticker import validate_ticker

    def normalize_symbol(value: str) -> tuple[str, str]:
        if not isinstance(value, str):
            raise TypeError("Native peer tickers must be strings")
        symbol = validate_ticker(value)
        if not re.fullmatch(r"[A-Z0-9]+(?:[.-][A-Z0-9]+)*", symbol):
            raise ValueError("Invalid native peer ticker")
        if re.fullmatch(r"(?:SH|SZ|BJ)?\d{6}", symbol) or symbol.endswith(
            (".SH", ".SS", ".SZ", ".BJ")
        ):
            raise ValueError("Use the Chinese financial entry for mainland shares")
        prefix, separator, suffix = symbol.rpartition(".")
        root = prefix if separator else symbol
        if not separator and not root[0].isalpha():
            raise ValueError("Native numeric tickers require a listing suffix")
        return symbol, suffix if separator else ""

    # Native _PEER_COMP_SET_MIN / _PEER_COMP_INPUT_MAX; tests assert parity.
    if isinstance(peers, (str, bytes)) or not 3 <= len(peers) <= 10:
        raise ValueError("Native peer comparison requires 3–10 peers")
    target, market = normalize_symbol(ticker)
    normalized = []
    for peer in peers:
        symbol, peer_market = normalize_symbol(peer)
        if peer_market != market:
            raise ValueError("Native peers must share the target's listing market")
        if symbol == target or symbol in normalized:
            raise ValueError("Native peers must be distinct and exclude the target")
        normalized.append(symbol)
    return target, tuple(normalized)
