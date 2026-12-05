"""Expose existing ACL-bound database reads and exact aggregates to the shared Agent."""

import json
from typing import Annotated
from uuid import uuid4

from pydantic import Field

from agentic_rag.capabilities.contracts import (
    CapabilityError,
    CapabilityInput,
    CapabilityOutput,
    CapabilityRegistration,
)
from agentic_rag.contracts import Evidence
from agentic_rag.data_platform.access_contracts import AccessRole
from agentic_rag.data_platform.contracts import SourceKind
from agentic_rag.data_platform.postgres_collection import PostgresCollectionError


class DataResourceInput(CapabilityInput):
    """List metadata using authenticated identity, with no caller-supplied scope."""


class DatabaseQueryInput(CapabilityInput):
    """Read an authorized configured view; SQL, relation and identity overrides are forbidden."""

    source_id: str = Field(min_length=1, max_length=120)
    filters: dict[
        Annotated[str, Field(min_length=1, max_length=128)],
        Annotated[str, Field(max_length=512)],
    ] = Field(default_factory=dict, max_length=20)
    limit: int = Field(default=50, ge=1, le=200)


class SemanticQueryInput(CapabilityInput):
    """Query administrator-defined metrics; callers cannot replace their formulas."""

    model_id: str = Field(min_length=1, max_length=120)
    filters: dict[
        Annotated[str, Field(min_length=1, max_length=128)],
        Annotated[str, Field(max_length=512)],
    ] = Field(default_factory=dict, max_length=20)
    refresh: bool = False


def register_data_capabilities(connections, semantic_models):
    """Reuse the same services as the workbench, without returning connection secrets.

    Every query enforces current tenant/source ACLs and read-only bounded
    PostgreSQL capture. Aggregation uses the complete configured snapshot;
    tool output limits are separately marked and cannot become partial totals.
    """

    async def resources(request, context):
        sources = []
        for source in connections.data.list_sources(context.principal):
            if source.kind != SourceKind.DATABASE:
                continue
            try:
                _, config = connections.store.load(
                    context.principal.tenant_id, source.id
                )
                connections.authorize_source(
                    context.principal, source.id, AccessRole.READER
                )
            except (KeyError, PermissionError, ValueError):
                continue
            sources.append(
                {"id": source.id, "name": source.name, "columns": config["columns"]}
            )
        return CapabilityOutput(
            structured_data={
                "databases": sources[:200],
                "semantic_models": [
                    {
                        key: model[key]
                        for key in ("id", "source_id", "definition", "revision")
                    }
                    for model in semantic_models.list(context.principal)
                    if model["enabled"]
                ],
                "read_only": True,
            },
            status="partial" if len(sources) > 200 else "success",
            warnings=("Only the first 200 available databases are listed.",)
            if len(sources) > 200
            else (),
        )

    async def read(request, context):
        try:
            source = connections.authorize_source(
                context.principal, request.source_id, AccessRole.READER
            )
            result = await connections.query(
                context.principal,
                request.source_id,
                limit=request.limit,
                filters=request.filters,
            )
            connections.authorize_source(
                context.principal, request.source_id, AccessRole.READER
            )
        except (KeyError, PermissionError) as error:
            raise CapabilityError(
                "data_access_denied", "Database is unavailable to this account"
            ) from error
        except (ValueError, PostgresCollectionError) as error:
            raise CapabilityError(
                "data_query_failed",
                "Could not query the configured database view; check filters and source health",
            ) from error
        return snapshot(
            source.name,
            result,
            "database_query",
            {"source_id": source.id, "filters": request.filters},
        )

    async def aggregate(request, context):
        try:
            model = next(
                (
                    model
                    for model in semantic_models.list(context.principal)
                    if model["id"] == request.model_id
                ),
                None,
            )
            if model is None:
                raise PermissionError("Model unavailable")
            result = await semantic_models.query(
                context.principal, request.model_id, request.filters, request.refresh
            )
            connections.authorize_source(
                context.principal, model["source_id"], AccessRole.READER
            )
        except (KeyError, PermissionError) as error:
            raise CapabilityError(
                "data_access_denied",
                "Semantic model is unavailable or paused for this account",
            ) from error
        except (ValueError, PostgresCollectionError) as error:
            raise CapabilityError(
                "data_query_failed",
                "Could not compute complete configured metrics; check filters and source health",
            ) from error
        return snapshot(
            model["definition"]["name"],
            result,
            "semantic_query",
            {
                "source_id": model["source_id"],
                "model_id": request.model_id,
                "filters": request.filters,
            },
        )

    return (
        CapabilityRegistration(
            "list_data_resources",
            "列出当前用户有权读取的数据库视图列名、语义模型及其指标定义；不返回连接凭据。查询前先用本工具发现资源 ID。",
            DataResourceInput,
            resources,
        ),
        CapabilityRegistration(
            "query_database",
            "只读查询已配置数据库视图，支持允许列的精确值过滤。结果截断时不能将展示行求和当作完整总额；财务聚合请使用 query_semantic_model。",
            DatabaseQueryInput,
            read,
        ),
        CapabilityRegistration(
            "query_semantic_model",
            "计算已授权语义模型的完整精确指标，如财务金额汇总。仅使用现有定义，支持精确值过滤，不执行自定义 SQL；数据超限将拒绝返回不完整总额。",
            SemanticQueryInput,
            aggregate,
        ),
    )


def snapshot(title, result, kind, metadata):
    """Return a citable query receipt, retaining truncation boundaries and exact decimal strings."""
    result = dict(result)
    rows, displayed, size = result["rows"], [], 0
    for row in rows[:200]:
        size += len(json.dumps(row, ensure_ascii=False).encode("utf-8"))
        if size > 128 * 1024:
            break
        displayed.append(row)
    truncated = bool(result.get("truncated")) or len(displayed) < len(rows)
    result.update(rows=displayed, displayed_rows=len(displayed), truncated=truncated)
    content = json.dumps(result, ensure_ascii=False)
    return CapabilityOutput(
        evidence=(
            Evidence(
                f"data_{uuid4().hex}",
                title,
                content,
                metadata={"kind": kind, **metadata},
            ),
        ),
        structured_data=result,
        status="partial" if truncated else "success",
        warnings=(
            "Displayed rows are truncated; do not treat their sum as the complete result.",
        )
        if truncated
        else (),
    )
