"""Explicit API model connection shared by platform-owned provider adapters."""

import json
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit


@dataclass(frozen=True, slots=True)
class ModelConnection:
    """API endpoint and model name; credentials are runtime-only and hidden in repr."""

    base_url: str
    model: str
    api_key: str = field(repr=False)
    extra_body: dict[str, Any] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        endpoint = urlsplit(self.base_url)
        if endpoint.scheme not in ("http", "https") or not endpoint.hostname:
            raise ValueError("model base URL must be an HTTP(S) endpoint")
        if (
            endpoint.username
            or endpoint.password
            or endpoint.query
            or endpoint.fragment
        ):
            raise ValueError(
                "model base URL must not contain credentials or query parameters"
            )
        if not self.model.strip() or not self.api_key.strip():
            raise ValueError("model name and API key are required")
        reserved = {
            "model",
            "messages",
            "tools",
            "tool_choice",
            "response_format",
            "stream",
            "max_tokens",
            "max_completion_tokens",
            "max_output_tokens",
            "parallel_tool_calls",
            "api_key",
            "authorization",
            "headers",
            "base_url",
        }
        if not isinstance(self.extra_body, dict) or reserved.intersection(
            self.extra_body
        ):
            raise ValueError(
                "model extra body must not override transport, tools or execution limits"
            )
        try:
            encoded = json.dumps(self.extra_body, allow_nan=False)
        except (ValueError, TypeError) as exc:
            raise ValueError("model extra body must contain valid JSON values") from exc
        if len(encoded) > 16384:
            raise ValueError("model extra body is too large")
        object.__setattr__(self, "extra_body", deepcopy(self.extra_body))
