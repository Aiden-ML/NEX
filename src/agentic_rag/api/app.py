"""FastAPI application factory for production and local deployments."""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack, ExitStack, asynccontextmanager
from dataclasses import dataclass
from time import perf_counter
from typing import Annotated, Any
from uuid import uuid4

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse

from agentic_rag import PROJECT_NAME
from agentic_rag.api.analytics import create_analytics_router
from agentic_rag.api.business import create_business_router
from agentic_rag.api.collaboration import create_collaboration_router
from agentic_rag.api.data_access import create_data_access_router
from agentic_rag.api.data_catalog import create_data_catalog_router
from agentic_rag.api.data_files import create_data_file_router
from agentic_rag.api.data_governance import create_governance_router
from agentic_rag.api.database_connections import create_database_connections_router
from agentic_rag.api.enterprise_access import create_enterprise_access_router
from agentic_rag.api.errors import configure_error_handlers
from agentic_rag.api.evaluation import create_evaluation_router
from agentic_rag.api.evaluation_datasets import create_dataset_versions_router
from agentic_rag.api.evaluation_presets import create_evaluation_presets_router
from agentic_rag.api.evaluation_tasks import create_evaluation_tasks_router
from agentic_rag.api.long_horizon import create_long_horizon_router
from agentic_rag.api.mcp_services import create_mcp_router
from agentic_rag.api.models import create_models_router
from agentic_rag.api.organization_accounts import create_organization_accounts_router
from agentic_rag.api.personal_space import create_personal_space_router
from agentic_rag.api.platform_requests import (
    CaseRequest,
    DatasetRequest,
    EvaluationRunRequest,
    GateRequest,
    ProcessRequest,
    ReviewRequest,
    SourceRequest,
    TextIngestRequest,
    TraceRequest,
    TraceStepRequest,
)
from agentic_rag.api.responses import public_value as _public
from agentic_rag.api.semantic_models import create_semantic_router
from agentic_rag.api.skills import create_skills_router
from agentic_rag.api.source_collection import create_source_collection_router
from agentic_rag.api.source_sync import create_source_sync_router
from agentic_rag.api.studio import create_studio_router
from agentic_rag.api.subagents import create_subagents_router
from agentic_rag.api.taskboard import create_taskboard_router
from agentic_rag.api.user_settings import create_user_settings_router
from agentic_rag.api.web_search import create_web_search_router
from agentic_rag.api.workspace import create_workspace_router
from agentic_rag.api.workspace_notices import create_notices_router
from agentic_rag.api.write_operations import create_write_operations_router
from agentic_rag.contracts import Principal
from agentic_rag.data_platform.cleaning import StandardTextCleaner
from agentic_rag.data_platform.collection_service import SourceCollectionService
from agentic_rag.data_platform.object_storage import ObjectStore
from agentic_rag.data_platform.qdrant import HttpEmbeddingProvider, QdrantIndexPublisher
from agentic_rag.data_platform.queue import RedisJobQueue
from agentic_rag.data_platform.remote_cleaning import (
    DataJuicerTextCleaner,
)
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.evaluation.contracts import (
    QualityGate,
    TraceRun,
    TraceStep,
)
from agentic_rag.evaluation.service import EvaluationService
from agentic_rag.long_horizon.service import LongHorizonService
from agentic_rag.long_horizon.store import TaskStore
from agentic_rag.persistence.chat_files import ChatFiles
from agentic_rag.persistence.enterprise_access import EnterpriseAccessStore
from agentic_rag.persistence.organization_accounts import OrganizationAccountStore
from agentic_rag.persistence.personal_space import PersonalSpaceStore
from agentic_rag.persistence.postgres import (
    PostgresDatabase,
    PostgresDataPlatformStore,
    PostgresEvaluationStore,
    PostgresIndexPublisher,
)
from agentic_rag.persistence.sqlite import (
    SQLiteDatabase,
    SQLiteDataPlatformStore,
    SQLiteEvaluationStore,
    SQLiteIndexPublisher,
)
from agentic_rag.persistence.workspace import WorkspaceStore
from agentic_rag.retrieval.managed_pipeshub import ManagedPipesHubRetriever
from agentic_rag.retrieval.pipeshub import PipesHubRetriever
from agentic_rag.retrieval.published import PublishedRetriever
from agentic_rag.retrieval.qdrant import QdrantRetriever
from agentic_rag.runtime.analytics import OrganizationAnalytics
from agentic_rag.runtime.auth import (
    HmacBearerAuthenticator,
    resolve_principal,
)
from agentic_rag.runtime.business import BusinessRuntime, build_business_runtime
from agentic_rag.runtime.chat_references import ChatReferences
from agentic_rag.runtime.collaboration import Collaboration
from agentic_rag.runtime.collection import load_collections
from agentic_rag.runtime.config import AppSettings
from agentic_rag.runtime.data_capabilities import register_data_capabilities
from agentic_rag.runtime.data_governance import DataGovernance, GovernedCleaner
from agentic_rag.runtime.database_connections import (
    DatabaseConnections,
    DatabaseConnectionStore,
)
from agentic_rag.runtime.enterprise_access import (
    EnterpriseAccessService,
    EnterpriseService,
)
from agentic_rag.runtime.evaluation_datasets import DatasetConflict, EvaluationDatasets
from agentic_rag.runtime.evaluation_presets import EvaluationPresets
from agentic_rag.runtime.evaluation_runner import EvaluationRunner
from agentic_rag.runtime.evaluation_tasks import EvaluationTasks
from agentic_rag.runtime.local_business import register_local_business
from agentic_rag.runtime.mcp_endpoints import McpHttpEndpoints
from agentic_rag.runtime.mcp_services import McpServices, permitted_mcp_environment
from agentic_rag.runtime.metrics import MetricsRegistry
from agentic_rag.runtime.models import ModelServices
from agentic_rag.runtime.ocr import OcrFallbackParser
from agentic_rag.runtime.organization_accounts import OrganizationAccounts
from agentic_rag.runtime.originals import build_original_store
from agentic_rag.runtime.publication import PublicationAccounts, build_publisher
from agentic_rag.runtime.semantic_models import SemanticModels
from agentic_rag.runtime.skills import Skills
from agentic_rag.runtime.source_sync import SourceSync
from agentic_rag.runtime.subagents import Subagents
from agentic_rag.runtime.taskboard import TaskboardGateway
from agentic_rag.runtime.taskboard_jobs import TaskboardJobs
from agentic_rag.runtime.user_settings import UserSettings
from agentic_rag.runtime.web_search import WebSearch
from agentic_rag.runtime.workspace import WorkspaceService
from agentic_rag.runtime.workspace_notices import WorkspaceNotices
from agentic_rag.runtime.write_operations import WriteOperations

# Preserve the factory and request-model import surface after responsibility splits.
__all__ = [
    "ApplicationState",
    "CaseRequest",
    "DatasetRequest",
    "EvaluationRunRequest",
    "GateRequest",
    "ProcessRequest",
    "ReviewRequest",
    "SourceRequest",
    "TextIngestRequest",
    "TraceRequest",
    "TraceStepRequest",
    "create_app",
]


@dataclass(slots=True)
class ApplicationState:
    """Factory-owned services and resources shared by authenticated routes."""

    settings: AppSettings
    database: Any
    data_service: DataPlatformService
    evaluation_service: EvaluationService
    enterprise_access: EnterpriseAccessService
    organization_accounts: OrganizationAccounts | None
    queue: RedisJobQueue | None = None
    metrics: MetricsRegistry | None = None


def create_app(
    settings: AppSettings | None = None,
    *,
    business_runtime: BusinessRuntime | None = None,
    original_store: ObjectStore | None = None,
) -> FastAPI:
    """Build data, evaluation and business APIs with host-owned dependencies.

    An injected business runtime supports tests and alternate composition roots.
    The application closes that runtime and owned storage through its lifespan.
    An injected original_store is caller-owned and never closed by this app.
    Only trusted composition code selects the backend, never HTTP parameters.
    """

    native_business_runtime = business_runtime is None
    settings = settings or AppSettings.from_env()
    settings.validate()
    collection_bindings = (
        load_collections(settings.source_collection_bindings_file)
        if settings.source_collection_bindings_file is not None
        else {}
    )
    publication = settings.pipeshub_publication
    if publication is not None and business_runtime is not None:
        raise ValueError("Managed publication requires the managed business retriever")
    native_pool = None
    managed_retriever = None
    long_horizon = None
    with ExitStack() as startup_cleanup:
        cleaner = None
        if settings.remote_cleaning is not None:
            cleaner = DataJuicerTextCleaner(settings.remote_cleaning)
            startup_cleanup.callback(cleaner.close)
        if original_store is None and settings.original_s3 is not None:
            original_store = build_original_store(settings.original_s3)
            startup_cleanup.callback(original_store.close)
        elif original_store is not None:
            verify_original_store = getattr(
                original_store, "verify_conditional_writes", None
            )
            if verify_original_store is not None:
                verify_original_store()
        if settings.database_url:
            database = PostgresDatabase(
                settings.database_url,
                connect_retries=settings.database_connect_retries,
                connect_retry_delay_seconds=settings.database_connect_retry_delay_seconds,
            )
            startup_cleanup.callback(database.close)
            data_store = PostgresDataPlatformStore(database)
            evaluation_store = PostgresEvaluationStore(database)
            default_index_publisher = PostgresIndexPublisher(database)
        else:
            database = SQLiteDatabase(settings.database_path)
            startup_cleanup.callback(database.close)
            data_store = SQLiteDataPlatformStore(database)
            evaluation_store = SQLiteEvaluationStore(database)
            default_index_publisher = SQLiteIndexPublisher(database)
        if publication is not None:
            accounts = PublicationAccounts(publication.bindings_file)
            index_publisher = build_publisher(
                publication, data_store, accounts, startup_cleanup
            )
            native_pool = httpx.AsyncClient(
                timeout=30, trust_env=False, follow_redirects=False
            )
            managed_retriever = ManagedPipesHubRetriever(
                data_store,
                PipesHubRetriever(publication.api_url, client=native_pool),
                accounts.get,
                store_id=publication.store_id,
            )
        elif settings.qdrant_url:
            embedding_provider = HttpEmbeddingProvider(
                settings.embedding_url,
                settings.embedding_model,
                dimension=settings.embedding_dimension,
                api_key=settings.embedding_api_key,
            )
            index_publisher = QdrantIndexPublisher(
                settings.qdrant_url,
                settings.qdrant_collection,
                embedding_provider,
                dimension=settings.embedding_dimension,
                api_key=settings.qdrant_api_key,
                startup_retries=settings.qdrant_startup_retries,
                startup_retry_delay_seconds=settings.qdrant_startup_retry_delay_seconds,
            )
        else:
            index_publisher = default_index_publisher
        close_publisher = getattr(index_publisher, "close", None)
        if close_publisher is not None:
            startup_cleanup.callback(close_publisher)
        queue = (
            RedisJobQueue(
                settings.queue_url,
                stream=settings.queue_stream,
                group=settings.queue_group,
                consumer=settings.queue_consumer,
                reclaim_idle_ms=settings.queue_reclaim_idle_ms,
                delete_after_ack=settings.queue_delete_after_ack,
            )
            if settings.queue_url
            else None
        )
        if queue is not None:
            startup_cleanup.callback(queue.close)
        metrics = MetricsRegistry()
        organization_accounts = (
            OrganizationAccounts(
                OrganizationAccountStore(database),
                HmacBearerAuthenticator(settings.auth_secret),
            )
            if settings.auth_mode == "bearer" and settings.auth_secret
            else None
        )
        user_settings = UserSettings(
            database, organization_accounts.store if organization_accounts else None
        )
        enterprise_access = EnterpriseAccessService(
            EnterpriseAccessStore(database),
            data_store,
            settings.workspace_admins,
            organization_accounts.store.is_admin if organization_accounts else None,
            managed_identity=(
                lambda caller: organization_accounts.store.session_identity(caller)[1]
            )
            if organization_accounts
            else None,
        )
        governance = DataGovernance(database, enterprise_access.is_admin)
        state = ApplicationState(
            settings=settings,
            database=database,
            data_service=DataPlatformService(
                data_store,
                index_publisher,
                cleaner=GovernedCleaner(cleaner or StandardTextCleaner(), governance),
                parser=OcrFallbackParser(settings.remote_ocr)
                if settings.remote_ocr is not None
                else None,
                queue=queue,
                lease_seconds=settings.processing_lease_seconds,
                original_store=original_store,
                original_grace_seconds=settings.original_grace_seconds,
                original_recheck_seconds=settings.original_recheck_seconds,
                is_grant_recipient=organization_accounts.store.is_grant_recipient
                if organization_accounts
                else None,
            ),
            evaluation_service=EvaluationService(evaluation_store),
            enterprise_access=enterprise_access,
            organization_accounts=organization_accounts,
            queue=queue,
            metrics=metrics,
        )
        rag_retriever = managed_retriever or (
            QdrantRetriever(state.data_service, index_publisher)
            if settings.qdrant_url
            else PublishedRetriever(state.data_service)
        )
        business_runtime = business_runtime or build_business_runtime(
            rag_retriever=rag_retriever
        )
        if settings.long_horizon_db_path and business_runtime.agent is not None:
            long_horizon = LongHorizonService(
                TaskStore(settings.long_horizon_db_path),
                business_runtime.agent.run_window,
            )
        workspace_store = WorkspaceStore(database)
        skills = Skills(
            database,
            enterprise_access.is_admin,
            (
                lambda caller, user_id: (
                    organization_accounts.store.session_identity(
                        Principal(caller.tenant_id, user_id)
                    )[1]
                    is not None
                )
            )
            if organization_accounts
            else None,
        )
        models = (
            ModelServices(
                database,
                settings.auth_secret,
                business_runtime.executor,
                business_runtime.agent,
                enterprise_access.is_admin,
                skills.member_exists,
                (lambda caller: organization_accounts.store.session_identity(caller)[1])
                if organization_accounts
                else None,
                service_access=enterprise_access.allows_service,
                clear_service_deny=enterprise_access.clear_service_deny,
            )
            if settings.auth_secret
            else None
        )
        mcp_services = (
            McpServices(
                database,
                settings.auth_secret,
                enterprise_access.is_admin,
                skills.member_exists,
                allowed_env=permitted_mcp_environment(),
                http_endpoints=McpHttpEndpoints.from_env(
                    production=settings.environment == "production"
                ),
                service_access=enterprise_access.allows_service,
            )
            if settings.auth_secret
            else None
        )
        web_search = (
            WebSearch(
                database,
                settings.auth_secret,
                enterprise_access.is_admin,
                skills.member_exists,
                business_runtime.executor,
                service_access=enterprise_access.allows_service,
                service_removed=enterprise_access.forget_service,
            )
            if settings.auth_secret
            else None
        )
        subagents = (
            Subagents(
                database,
                models,
                enterprise_access.is_admin,
                skills.member_exists,
                service_access=enterprise_access.allows_service,
            )
            if models
            else None
        )

        def enterprise_service_inventory(principal):
            """Project only enterprise names/IDs; never return secret configuration."""
            choices = []
            for kind, service in (
                ("model", models),
                ("mcp", mcp_services),
                ("subagent", subagents),
            ):
                if service:
                    choices.extend(
                        EnterpriseService(
                            kind, item["id"], item["name"], item["enabled"]
                        )
                        for item in service.list(principal)
                        if item.get("scope") == "enterprise"
                    )
            if web_search:
                choices.extend(
                    EnterpriseService(
                        "search_engine", item["id"], item["name"], item["enabled"]
                    )
                    for item in web_search.configuration(principal)["engines"]
                )
            return sorted(choices, key=lambda item: (item.kind, item.id))

        enterprise_access.service_inventory = enterprise_service_inventory
        if native_business_runtime and models:
            register_local_business(
                business_runtime.executor, state.data_service, retriever=rag_retriever
            )
        personal_space = PersonalSpaceStore(database)
        write_operations = WriteOperations(
            database, workspace_store, personal_space, mcp_services
        )
        workspace = WorkspaceService(
            workspace_store,
            business_runtime.agent,
            skills,
            models,
            mcp_services=mcp_services,
            subagents=subagents,
            user_settings=user_settings,
            write_operations=write_operations,
        )
        taskboard = TaskboardGateway(
            database,
            enterprise_access.is_admin,
            (lambda caller: organization_accounts.store.session_identity(caller)[1])
            if organization_accounts
            else None,
        )
        taskboard_jobs = TaskboardJobs(taskboard, models, workspace)
        notices = WorkspaceNotices(database)
        evaluation_presets = EvaluationPresets(database)
        evaluation_datasets = EvaluationDatasets(database, state.evaluation_service)
        evaluation_runner = EvaluationRunner(
            state.evaluation_service,
            business_runtime,
            models,
            evaluation_presets,
            evaluation_datasets,
        )
        evaluation_tasks = EvaluationTasks(
            database, evaluation_runner, enterprise_access.is_admin, notices
        )
        references = ChatReferences(
            state.data_service, ChatFiles(database, workspace_store)
        )
        owned_cleanup = startup_cleanup.pop_all()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        async with AsyncExitStack() as cleanup:
            cleanup.callback(owned_cleanup.close)
            cleanup.push_async_callback(business_runtime.close)
            if native_pool is not None:
                cleanup.push_async_callback(native_pool.aclose)
            scheduler = asyncio.create_task(workspace.poll())
            board_scheduler = asyncio.create_task(taskboard_jobs.poll())
            reminder_scheduler = asyncio.create_task(notices.poll())
            evaluation_scheduler = asyncio.create_task(evaluation_tasks.poll())
            sync_scheduler = (
                asyncio.create_task(source_sync.poll()) if source_sync else None
            )
            try:
                yield
            finally:
                scheduler.cancel()
                board_scheduler.cancel()
                reminder_scheduler.cancel()
                evaluation_scheduler.cancel()
                if sync_scheduler:
                    sync_scheduler.cancel()
                await asyncio.gather(
                    scheduler,
                    board_scheduler,
                    reminder_scheduler,
                    evaluation_scheduler,
                    *([sync_scheduler] if sync_scheduler else []),
                    return_exceptions=True,
                )

    app = FastAPI(
        title=f"{PROJECT_NAME} API",
        version="0.1.0",
        docs_url="/docs" if settings.docs_enabled else None,
        redoc_url="/redoc" if settings.docs_enabled else None,
        openapi_url="/openapi.json" if settings.docs_enabled else None,
        lifespan=lifespan,
    )
    app.state.platform = state
    app.state.model_services = models
    app.state.taskboard = taskboard
    app.include_router(create_taskboard_router(taskboard, _principal, taskboard_jobs))
    app.include_router(create_notices_router(notices, _principal))
    app.include_router(create_user_settings_router(user_settings, _principal))
    app.include_router(
        create_analytics_router(
            OrganizationAnalytics(database, enterprise_access.is_admin, user_settings),
            _principal,
        )
    )
    if web_search:
        app.include_router(create_web_search_router(web_search, _principal))
    app.include_router(
        create_evaluation_tasks_router(evaluation_tasks, _evaluation_principal)
    )
    app.include_router(
        create_evaluation_presets_router(evaluation_presets, _evaluation_principal)
    )
    app.include_router(
        create_collaboration_router(
            Collaboration(
                database,
                organization_accounts.store if organization_accounts else None,
                state.data_service,
                notices,
            ),
            _principal,
        )
    )
    app.include_router(
        create_business_router(business_runtime, _principal, models=models)
    )
    app.include_router(create_workspace_router(workspace, references, _principal))
    app.include_router(create_write_operations_router(write_operations, _principal))
    app.include_router(create_skills_router(skills, _principal))
    if models:
        app.include_router(create_models_router(models, _principal))
    if mcp_services:
        app.include_router(create_mcp_router(mcp_services, _principal))
    if subagents:
        app.include_router(create_subagents_router(subagents, _principal))
    app.include_router(create_personal_space_router(personal_space, _principal))
    app.include_router(create_enterprise_access_router(enterprise_access, _principal))
    if organization_accounts is not None:
        app.include_router(
            create_organization_accounts_router(organization_accounts, _principal)
        )
    app.include_router(
        create_studio_router(
            state.data_service,
            state.evaluation_service,
            business_runtime,
            _principal,
            is_admin=enterprise_access.is_admin,
            account_identity=(
                organization_accounts.store.session_identity
                if organization_accounts
                else lambda _: (None, None)
            ),
            long_horizon_available=long_horizon is not None,
            models=models,
            data_runtime={
                "cleaning_backend": "data_juicer"
                if settings.remote_cleaning
                else "standard",
                "publication_configured": settings.pipeshub_publication is not None,
                "cube_configured": False,
            },
        )
    )
    if long_horizon is not None:
        app.include_router(create_long_horizon_router(long_horizon, _principal))
    app.include_router(
        create_evaluation_router(
            state.evaluation_service,
            business_runtime,
            _evaluation_principal,
            models=models,
            presets=evaluation_presets,
            datasets=evaluation_datasets,
        )
    )
    app.include_router(
        create_dataset_versions_router(evaluation_datasets, _evaluation_principal)
    )
    app.include_router(create_data_file_router(state.data_service, _principal))
    app.include_router(create_data_access_router(state.data_service, _principal))
    app.include_router(create_data_catalog_router(state.data_service, _principal))
    app.include_router(create_governance_router(governance, _principal))
    database_connections = (
        DatabaseConnections(
            DatabaseConnectionStore(database, settings.auth_secret), state.data_service
        )
        if settings.auth_secret
        else None
    )
    if database_connections:
        semantic_models = SemanticModels(database, database_connections)
        if native_business_runtime:
            for registration in register_data_capabilities(
                database_connections, semantic_models
            ):
                business_runtime.executor.configure(registration.name, registration)
        app.include_router(
            create_database_connections_router(database_connections, _principal)
        )
        app.include_router(create_semantic_router(semantic_models, _principal))
    source_collector = SourceCollectionService(
        state.data_service,
        collection_bindings,
        database_connections.collection_binding if database_connections else None,
    )
    app.include_router(create_source_collection_router(source_collector, _principal))
    source_sync = (
        SourceSync(
            database, database_connections, source_collector, enterprise_access.is_admin
        )
        if database_connections
        else None
    )
    if source_sync:
        app.include_router(create_source_sync_router(source_sync, _principal))
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_origins),
            allow_credentials=False,
            allow_methods=["GET", "POST", "DELETE", "PUT", "PATCH"],
            allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        )

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        started_at = perf_counter()
        request_id = request.headers.get("X-Request-ID") or uuid4().hex
        request.state.request_id = request_id
        response = await call_next(request)
        metrics.record_request(
            request.method,
            response.status_code,
            perf_counter() - started_at,
        )
        response.headers["X-Request-ID"] = request_id
        return response

    @app.get("/health/live", tags=["health"])
    def liveness() -> dict[str, str]:
        return {"status": "ok", "service": "agentic-rag"}

    @app.get("/health/ready", tags=["health"])
    def readiness() -> dict[str, str]:
        try:
            database.execute("SELECT 1")
        except Exception as exc:
            raise HTTPException(status_code=503, detail="storage is not ready") from exc
        if queue is not None:
            try:
                is_queue_ready = queue.ping()
            except Exception as exc:
                raise HTTPException(
                    status_code=503, detail="queue is not ready"
                ) from exc
            if not is_queue_ready:
                raise HTTPException(status_code=503, detail="queue is not ready")
        is_index_ready = getattr(index_publisher, "is_ready", None)
        if is_index_ready is not None and not is_index_ready():
            raise HTTPException(status_code=503, detail="index is not ready")
        return {"status": "ready", "storage": "ok"}

    @app.get("/metrics", response_class=PlainTextResponse, tags=["health"])
    def metrics_endpoint(
        _: Annotated[Principal, Depends(_principal)],
    ) -> PlainTextResponse:
        return PlainTextResponse(
            metrics.render(),
            media_type="text/plain; version=0.0.4; charset=utf-8",
        )

    @app.post("/v1/data/sources", status_code=status.HTTP_201_CREATED, tags=["data"])
    def register_source(
        payload: SourceRequest, principal: Annotated[Principal, Depends(_principal)]
    ):
        """Create and enroll enterprise sources atomically; members create personal sources."""
        if payload.scope == "enterprise":
            state.enterprise_access.require_admin(principal)
        with state.enterprise_access.store.transaction(principal.tenant_id):
            source = state.data_service.register_source(
                principal, **payload.model_dump(exclude={"scope"})
            )
            if payload.scope == "enterprise":
                state.enterprise_access.set_source(principal, source.id, listed=True)
        return {**_public(source), "scope": payload.scope}

    @app.get("/v1/data/sources", tags=["data"])
    def list_sources(principal: Annotated[Principal, Depends(_principal)]):
        """Report the effective role so clients can show permissible source actions."""
        enterprise_ids = state.enterprise_access.source_ids(principal)
        return [
            {
                **_public(source),
                "access_role": role.value,
                "scope": "enterprise" if source.id in enterprise_ids else "personal",
            }
            for source, role in state.data_service.list_sources_with_roles(principal)
        ]

    @app.post("/v1/data/documents/{version_id}/process", tags=["data"])
    def process_document(
        version_id: str,
        payload: ProcessRequest,
        principal: Annotated[Principal, Depends(_principal)],
    ):
        version = state.data_service.process_document(
            principal, version_id, payload.job_id
        )
        return _public(version)

    @app.post("/v1/data/jobs/{job_id}/retry", tags=["data"])
    def retry_job(job_id: str, principal: Annotated[Principal, Depends(_principal)]):
        return _public(state.data_service.retry_job(principal, job_id))

    @app.post(
        "/v1/evaluations/datasets",
        status_code=status.HTTP_201_CREATED,
        tags=["evaluation"],
    )
    def create_dataset(
        payload: DatasetRequest,
        principal: Annotated[Principal, Depends(_evaluation_principal)],
    ):
        try:
            dataset = evaluation_datasets.create(principal, **payload.model_dump())
        except DatasetConflict as error:
            raise HTTPException(409, str(error)) from error
        return _public(dataset)

    @app.get("/v1/evaluations/datasets", tags=["evaluation"])
    def list_datasets(principal: Annotated[Principal, Depends(_evaluation_principal)]):
        return evaluation_datasets.list(principal)

    @app.get("/v1/evaluations/datasets/{dataset_id}/cases", tags=["evaluation"])
    def list_cases(
        dataset_id: str, principal: Annotated[Principal, Depends(_evaluation_principal)]
    ):
        return [
            _public(case)
            for case in state.evaluation_service.list_cases(
                principal, dataset_id=dataset_id
            )
        ]

    @app.post(
        "/v1/evaluations/datasets/{dataset_id}/cases",
        status_code=status.HTTP_201_CREATED,
        tags=["evaluation"],
    )
    def add_case(
        dataset_id: str,
        payload: CaseRequest,
        principal: Annotated[Principal, Depends(_evaluation_principal)],
    ):
        try:
            case = evaluation_datasets.add_case(
                principal, dataset_id=dataset_id, **payload.model_dump()
            )
        except DatasetConflict as error:
            raise HTTPException(409, str(error)) from error
        return _public(case)

    @app.post(
        "/v1/evaluations/traces",
        status_code=status.HTTP_202_ACCEPTED,
        tags=["evaluation"],
    )
    def record_trace(
        payload: TraceRequest,
        principal: Annotated[Principal, Depends(_evaluation_principal)],
    ):
        trace = TraceRun(
            id=f"trace_{uuid4().hex}",
            tenant_id=principal.tenant_id,
            case_id=payload.case_id,
            target_version=payload.target_version,
            prompt=payload.prompt,
            answer=payload.answer,
            steps=tuple(
                TraceStep(id=f"step_{uuid4().hex}", **step.model_dump())
                for step in payload.steps
            ),
            status=payload.status,
            latency_ms=payload.latency_ms,
            prompt_tokens=payload.prompt_tokens,
            completion_tokens=payload.completion_tokens,
            cost_usd=payload.cost_usd,
            error=payload.error,
        )
        return _public(evaluation_datasets.record_trace(principal, trace))

    @app.post(
        "/v1/evaluations/runs", status_code=status.HTTP_201_CREATED, tags=["evaluation"]
    )
    def evaluate(
        payload: EvaluationRunRequest,
        principal: Annotated[Principal, Depends(_evaluation_principal)],
    ):
        gate = (
            QualityGate(payload.gate.name, payload.gate.minimums)
            if payload.gate
            else None
        )
        return _public(
            state.evaluation_service.evaluate_dataset(
                principal,
                dataset_id=payload.dataset_id,
                target_version=payload.target_version,
                gate=gate,
                trace_ids=payload.trace_ids,
            )
        )

    @app.get("/v1/evaluations/runs", tags=["evaluation"])
    def list_runs(
        principal: Annotated[Principal, Depends(_evaluation_principal)],
        dataset_id: str | None = None,
    ):
        return [
            _public(run)
            for run in state.evaluation_service.list_runs(
                principal, dataset_id=dataset_id
            )
        ]

    @app.post(
        "/v1/evaluations/traces/{trace_id}/reviews",
        status_code=status.HTTP_201_CREATED,
        tags=["evaluation"],
    )
    def review(
        trace_id: str,
        payload: ReviewRequest,
        principal: Annotated[Principal, Depends(_evaluation_principal)],
    ):
        if payload.reviewer_id is not None and payload.reviewer_id != principal.user_id:
            raise PermissionError("reviewer must match the authenticated user")
        return _public(
            state.evaluation_service.submit_human_review(
                principal,
                trace_id=trace_id,
                reviewer_id=principal.user_id,
                label=payload.label,
                comment=payload.comment,
            )
        )

    configure_error_handlers(app)

    return app


def _principal(request: Request) -> Principal:
    """Resolve the caller and enforce the configured password-session store."""
    state: ApplicationState = request.app.state.platform
    if state.organization_accounts is not None:
        return state.organization_accounts.authenticate(
            request.headers.get("Authorization")
        )
    settings = state.settings
    return resolve_principal(
        request, auth_mode=settings.auth_mode, auth_secret=settings.auth_secret
    )


def _evaluation_principal(request: Request) -> Principal:
    """Require an administrator for managed organizations and rostered deployments."""

    principal = _principal(request)
    state: ApplicationState = request.app.state.platform
    accounts = state.organization_accounts
    is_managed_tenant = (
        accounts is not None
        and accounts.store.organization_slug(principal.tenant_id) is not None
    )
    if (state.settings.workspace_admins or is_managed_tenant) and not (
        state.enterprise_access.is_admin(principal)
    ):
        raise PermissionError("workspace administrator access is required")
    return principal
