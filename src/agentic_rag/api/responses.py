"""JSON serialization and request-correlated error responses for the core API."""

import logging
from typing import Any

from fastapi import Request

LOGGER = logging.getLogger(__name__)


def public_value(value: Any) -> dict[str, Any]:
    """Serialize domain dataclasses to JSON-safe fields without changing their shape."""
    if hasattr(value, "__dataclass_fields__"):
        from dataclasses import asdict

        result = asdict(value)
        return _json_safe(result)
    return {"value": value}


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if hasattr(value, "value"):
        return value.value
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def error_response(
    code: int,
    message: str,
    request: Request,
    *,
    extra: dict[str, Any] | None = None,
):
    """Build a safe error; extra details must come only from server-controlled fields."""
    from fastapi.responses import JSONResponse

    LOGGER.warning(
        "request_failed request_id=%s status=%s message=%s",
        request.state.request_id,
        code,
        message,
    )
    return JSONResponse(
        status_code=code,
        content={
            **(extra or {}),
            "error": message,
            "request_id": request.state.request_id,
        },
    )
