"""Register safe HTTP translations for domain and infrastructure failures."""

from fastapi import FastAPI, Request, status

from agentic_rag.api.responses import error_response, public_value
from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.data_platform.http_collection import HttpCollectionError
from agentic_rag.data_platform.jobs import JobBusy, JobExhausted, LeaseLost
from agentic_rag.data_platform.object_storage import ObjectStoreError
from agentic_rag.data_platform.originals import OriginalUploadError
from agentic_rag.data_platform.pipeshub_publication import PublicationError
from agentic_rag.data_platform.postgres_collection import PostgresCollectionError
from agentic_rag.data_platform.remote_cleaning import RemoteCleaningError
from agentic_rag.long_horizon.store import TaskArchiveError, TaskConflict
from agentic_rag.persistence.workspace import WorkspaceBusy
from agentic_rag.runtime.auth import AuthenticationError
from agentic_rag.runtime.enterprise_access import AccessRequestDecided


def configure_error_handlers(app: FastAPI) -> None:
    """Attach domain-to-HTTP mappings and preserve request IDs and safe detail fields.

    Call once when composing the application. This changes its exception handler
    registry, not domain state. Infrastructure failures use fixed messages; only
    explicitly server-controlled fields are included in extra response details.
    """

    @app.exception_handler(CapabilityError)
    async def handle_capability_error(request: Request, exc: CapabilityError):
        code = {
            "unknown_capability": 404,
            "data_unavailable": 404,
            "invalid_input": 422,
            "access_denied": 403,
            "upstream_access_denied": 403,
            "not_configured": 503,
            "timeout": 504,
            "upstream_timeout": 504,
        }.get(exc.code, 502)
        from fastapi.responses import JSONResponse

        return JSONResponse(
            status_code=code,
            content={
                "error": str(exc),
                "code": exc.code,
                "retryable": exc.retryable,
                "run_id": exc.run_id,
                "request_id": request.state.request_id,
                "trace": public_value(exc.trace) if exc.trace else None,
            },
        )

    @app.exception_handler(AuthenticationError)
    async def handle_authentication_error(request: Request, exc: AuthenticationError):
        return error_response(status.HTTP_401_UNAUTHORIZED, str(exc), request)

    @app.exception_handler(OriginalUploadError)
    async def handle_original_upload_error(request: Request, exc: OriginalUploadError):
        return error_response(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Original upload did not complete",
            request,
            extra={"upload_id": exc.upload_id},
        )

    @app.exception_handler(ObjectStoreError)
    async def handle_object_store_error(request: Request, exc: ObjectStoreError):
        return error_response(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Original storage is unavailable",
            request,
        )

    @app.exception_handler(RemoteCleaningError)
    async def handle_remote_cleaning_error(request: Request, exc: RemoteCleaningError):
        return error_response(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Remote cleaning is unavailable",
            request,
        )

    @app.exception_handler(PublicationError)
    async def handle_publication_error(request: Request, exc: PublicationError):
        return error_response(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "PipesHub publication did not complete",
            request,
            extra={"publication_error": str(exc)},
        )

    @app.exception_handler(HttpCollectionError)
    @app.exception_handler(PostgresCollectionError)
    async def handle_collection_error(
        request: Request, exc: HttpCollectionError | PostgresCollectionError
    ):
        return error_response(
            status.HTTP_502_BAD_GATEWAY,
            "Source collection did not complete",
            request,
            extra={"collection_error": exc.code},
        )

    @app.exception_handler(PermissionError)
    async def handle_permission_error(request: Request, exc: PermissionError):
        return error_response(status.HTTP_403_FORBIDDEN, str(exc), request)

    @app.exception_handler(KeyError)
    async def handle_not_found(request: Request, exc: KeyError):
        return error_response(status.HTTP_404_NOT_FOUND, "resource not found", request)

    @app.exception_handler(JobBusy)
    @app.exception_handler(LeaseLost)
    @app.exception_handler(JobExhausted)
    @app.exception_handler(TaskConflict)
    @app.exception_handler(WorkspaceBusy)
    @app.exception_handler(AccessRequestDecided)
    async def handle_execution_conflict(request: Request, exc: ValueError):
        return error_response(status.HTTP_409_CONFLICT, str(exc), request)

    @app.exception_handler(ValueError)
    async def handle_validation_error(request: Request, exc: ValueError):
        return error_response(status.HTTP_400_BAD_REQUEST, str(exc), request)

    @app.exception_handler(TaskArchiveError)
    async def handle_task_archive_error(request: Request, exc: TaskArchiveError):
        return error_response(status.HTTP_413_CONTENT_TOO_LARGE, str(exc), request)
