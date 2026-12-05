"""Check availability of native financial outputs without recalculating numbers."""

from collections.abc import Mapping
from typing import Any

REQUIRED_FINANCIAL_STEPS = {
    "equity_research_report": ("data_collection", "thesis"),
    "valuation_analysis": ("historical_data", "dcf_calc"),
    "peer_comparison": ("target_data", "statistical_bench"),
    # financial_context is a text step and is not stored in structured_data.
    "earnings_analysis": ("earnings_data",),
    "investment_committee_memo": ("financial_analysis",),
    "buyout_analysis": ("data_collection", "lbo_calculation"),
    "dividend_valuation": ("historical_data", "ddm_calc"),
}


def financial_result_warnings(
    capability: str, data: Mapping[str, Any]
) -> tuple[str, ...]:
    """Report missing required outputs, empty samples and nested native warnings.

    Checks establish output availability, not financial correctness. Negative
    returns remain valid observations. Native values and formulas are preserved.
    """

    warnings = []
    for step in REQUIRED_FINANCIAL_STEPS.get(capability, ()):
        if not isinstance(data.get(step), Mapping) or not data[step]:
            warnings.append(f"Required financial output is unavailable: {step}.")
    earnings = data.get("earnings_data")
    if isinstance(earnings, Mapping) and not earnings.get("surprises"):
        warnings.append(
            "Earnings history has no observed quarters; default zero aggregates are not measured rates."
        )
    peers = data.get("statistical_bench")
    if isinstance(peers, Mapping) and not peers.get("peers"):
        warnings.append("Peer comparison has no observed peer companies.")
    lbo = data.get("lbo_calculation")
    if isinstance(lbo, Mapping) and (lbo.get("irr") is None or lbo.get("moic") is None):
        warnings.append("LBO returns are undefined for the reported capital structure.")
    _collect_warnings(data, warnings)
    return tuple(dict.fromkeys(warnings))


def _collect_warnings(value: Any, warnings: list[str]) -> None:
    if isinstance(value, Mapping):
        native_warnings = value.get("warnings")
        if isinstance(native_warnings, list):
            warnings.extend(
                item
                for item in native_warnings
                if isinstance(item, str) and item.strip()
            )
        for key, item in value.items():
            if key != "warnings":
                _collect_warnings(item, warnings)
    elif isinstance(value, list):
        for item in value:
            _collect_warnings(item, warnings)
