"""Authenticated session profile and read-only workbench dashboards."""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.catalog_contracts import CatalogPage, CatalogQuery
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.evaluation.contracts import EvaluationRun
from agentic_rag.evaluation.service import EvaluationService
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.models import ModelServices


class CleaningPreviewInput(BaseModel):
    """Only sample text; browser input cannot change the worker's cleaning policy."""

    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=20000)


@dataclass(frozen=True, slots=True)
class SessionProfile:
    """Verified identity and discoverable runtime features for the workbench."""

    tenant_id: str
    user_id: str
    role: str
    agent_available: bool
    model_id: str | None
    long_horizon_available: bool
    capabilities: tuple[str, ...]
    organization_slug: str | None
    username: str | None


@dataclass(frozen=True, slots=True)
class DataOverview:
    """Source counts and an authorized first page of actual document states."""

    source_counts: dict[str, int]
    documents: CatalogPage


@dataclass(frozen=True, slots=True)
class EvaluationOverview:
    """Counts over visible records and the latest ten saved evaluation runs."""

    dataset_count: int
    run_count: int
    passed_count: int
    failed_count: int
    ungated_count: int
    recent_runs: tuple[EvaluationRun, ...]


def create_studio_router(
    data: DataPlatformService,
    evaluation: EvaluationService,
    runtime: BusinessRuntime,
    principal_dependency: Callable[..., Principal],
    *,
    is_admin: Callable[[Principal], bool],
    account_identity: Callable[[Principal], tuple[str | None, str | None]],
    long_horizon_available: bool,
    models: ModelServices | None = None,
    data_runtime: dict | None = None,
) -> APIRouter:
    """Return actual records, using the server-defined role and existing resource ACLs."""

    router = APIRouter(prefix="/v1", tags=["workbench"])
    Caller = Annotated[Principal, Depends(principal_dependency)]

    def require_admin(principal: Caller) -> Principal:
        if not is_admin(principal):
            raise PermissionError("workspace administrator access is required")
        return principal

    Admin = Annotated[Principal, Depends(require_admin)]

    @router.get("/session")
    def profile(principal: Caller) -> SessionProfile:
        """Report the authenticated user's identity without returning the credential."""

        organization_slug, username = account_identity(principal)
        selection = models.selection(principal) if models else None
        return SessionProfile(
            principal.tenant_id,
            principal.user_id,
            "admin" if is_admin(principal) else "member",
            bool(selection["selected_id"]) if selection else runtime.agent is not None,
            selection["model"]
            if selection
            else runtime.agent.model_id
            if runtime.agent is not None
            else None,
            long_horizon_available,
            tuple(item.name for item in runtime.executor.registrations()),
            organization_slug,
            username,
        )

    @router.get("/workspace/admin/data")
    def data_overview(principal: Admin) -> DataOverview:
        """Read visible source counts and a catalog page without loading file bodies."""

        return DataOverview(
            dict(Counter(source.kind.value for source in data.list_sources(principal))),
            data.catalog.documents(principal, CatalogQuery(limit=20)),
        )

    @router.get("/workspace/admin/data/runtime")
    def data_configuration(principal: Admin):
        """Report configured integrations without claiming untested services are healthy."""
        return data_runtime or {
            "cleaning_backend": "standard",
            "publication_configured": False,
            "cube_configured": False,
        }

    @router.post("/workspace/admin/data/clean")
    def preview_cleaning(payload: CleaningPreviewInput, principal: Admin):
        """Apply the same cleaner used by document processing; no sample is retained."""
        return data.preview_cleaning(payload.text, principal=principal)

    @router.get("/workspace/admin/evaluations")
    def evaluation_overview(principal: Admin) -> EvaluationOverview:
        """Summarize stored runs without exposing other users' private traces."""

        datasets = evaluation.list_datasets(principal)
        runs = evaluation.list_runs(principal)
        return EvaluationOverview(
            len(datasets),
            len(runs),
            sum(run.passed is True for run in runs),
            sum(run.passed is False for run in runs),
            sum(run.passed is None for run in runs),
            tuple(
                sorted(runs, key=lambda run: (run.created_at, run.id), reverse=True)[
                    :10
                ]
            ),
        )

    return router
