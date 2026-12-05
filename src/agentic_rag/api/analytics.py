"""Administrator-only organization usage with bounded period/member filters."""

from collections.abc import Callable
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Query

from agentic_rag.contracts import Principal
from agentic_rag.runtime.analytics import OrganizationAnalytics


def create_analytics_router(
    service: OrganizationAnalytics, principal_dependency: Callable[..., Principal]
):
    """Read aggregate observations; no raw member conversations are exposed."""
    router = APIRouter(prefix="/v1/workspace/admin", tags=["analytics"])
    Caller = Annotated[Principal, Depends(principal_dependency)]

    @router.get("/analytics")
    def analytics(
        principal: Caller,
        days: Annotated[int, Query(ge=7, le=90)] = 30,
        timezone: Annotated[str, Query(max_length=100)] = "Asia/Shanghai",
        user_id: Annotated[str | None, Query(max_length=160)] = None,
    ):
        if days not in {7, 30, 90}:
            raise HTTPException(422, "Choose 7, 30 or 90 days")
        try:
            ZoneInfo(timezone)
        except (ValueError, ZoneInfoNotFoundError) as error:
            raise HTTPException(422, "Unknown timezone") from error
        return service.read(principal, days, timezone, user_id)

    return router
