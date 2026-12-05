"""Body-free catalog SQL, with effective ACL filtering before keyset pagination.

One statement reads latest revision, latest task and original summary together.
No raw content, cleaned text, arbitrary metadata, or private storage keys are
selected. The memory adapter cross-checks this SQL against ResourceAccessControl.
"""

from datetime import datetime

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.catalog_contracts import (
    CatalogEntry,
    CatalogJob,
    CatalogQuery,
    quality_status,
    validate_history,
)
from agentic_rag.data_platform.contracts import DocumentStatus, JobStatus

CATALOG_SCHEMA = """
CREATE INDEX IF NOT EXISTS idx_catalog_jobs_resource
    ON processing_jobs (tenant_id, resource_id, created_at, id);
CREATE INDEX IF NOT EXISTS idx_catalog_versions_source
    ON document_versions (tenant_id, source_id, status, document_key);
"""

_DOCUMENT_ACCESS_SQL = """
(? = 1 OR EXISTS (
    SELECT 1 FROM resource_policies dp
    WHERE dp.tenant_id = v.tenant_id AND dp.kind = 'document'
      AND dp.resource_id = v.document_key AND dp.parent_source_id = v.source_id
      AND (dp.owner_id = ? OR EXISTS (
          SELECT 1 FROM resource_grants dg
          WHERE dg.tenant_id = dp.tenant_id AND dg.kind = dp.kind
            AND dg.resource_id = dp.resource_id AND dg.user_id = ?{document_grant_filter}
      ) OR (dp.inherit_from_source = 1 AND EXISTS (
          SELECT 1 FROM resource_policies sp
          WHERE sp.tenant_id = v.tenant_id AND sp.kind = 'source'
            AND sp.resource_id = v.source_id
            AND (sp.owner_id = ? OR EXISTS (
                SELECT 1 FROM resource_grants sg
                WHERE sg.tenant_id = sp.tenant_id AND sg.kind = sp.kind
                  AND sg.resource_id = sp.resource_id AND sg.user_id = ?{source_grant_filter}
                {enterprise_reader}
            ))
      )))
))
"""

DOCUMENT_VISIBILITY_SQL = _DOCUMENT_ACCESS_SQL.format(
    document_grant_filter="",
    source_grant_filter="",
    enterprise_reader="""UNION ALL
                SELECT 1 FROM enterprise_source_readers er
                WHERE er.tenant_id = sp.tenant_id AND er.source_id = sp.resource_id AND er.user_id = ?""",
)
_DOCUMENT_EDITABILITY_SQL = _DOCUMENT_ACCESS_SQL.format(
    document_grant_filter=" AND dg.role IN ('editor', 'manager')",
    source_grant_filter=" AND sg.role IN ('editor', 'manager')",
    enterprise_reader="",
)

_SELECT = f"""
SELECT v.id, v.source_id, v.document_key, v.version, v.name, v.content_type,
    v.status, v.created_at, v.published_at, v.raw_object_id,
    {_DOCUMENT_EDITABILITY_SQL} AS can_edit,
    __QUALITY_STATUS__ AS quality_status, r.sha256,
    CASE WHEN r.id IS NULL THEN 'unavailable'
         WHEN o.raw_object_id IS NULL THEN 'inline'
         WHEN o.status = 'committed' AND o.sha256 = r.sha256 AND o.source_id = r.source_id
              THEN 'remote' ELSE 'unavailable' END AS original_storage,
    CASE WHEN r.id IS NULL THEN NULL
         WHEN o.raw_object_id IS NULL THEN length(r.content)
         WHEN o.status = 'committed' AND o.sha256 = r.sha256 AND o.source_id = r.source_id
              THEN o.size_bytes ELSE NULL END AS original_size_bytes,
    j.id AS job_id, j.operation AS job_operation, j.status AS job_status,
    j.attempt AS job_attempt, j.updated_at AS job_updated_at
FROM document_versions v
LEFT JOIN raw_objects r ON r.id = v.raw_object_id
    AND r.tenant_id = v.tenant_id AND r.source_id = v.source_id
LEFT JOIN original_uploads o ON o.raw_object_id = v.raw_object_id AND o.tenant_id = v.tenant_id
LEFT JOIN processing_jobs j ON j.id = (
    SELECT p.id FROM processing_jobs p WHERE p.tenant_id = v.tenant_id AND p.resource_id = v.id
    ORDER BY p.created_at DESC, p.id DESC LIMIT 1
)
WHERE v.tenant_id = ? AND
"""


class SQLCatalogMixin:
    """Read-only SQLite/PG mapper; hosts select their binary collation/function."""

    _catalog_collation = "BINARY"
    _catalog_contains = "instr"
    _catalog_quality = "json_extract(v.cleaning_report_json, '$.status')"

    def get_catalog_entry(
        self, principal: Principal, version_id: str
    ) -> CatalogEntry | None:
        """Fetch one authorized metadata anchor without loading processed text."""
        statement = (
            _SELECT.replace("__QUALITY_STATUS__", self._catalog_quality)
            + DOCUMENT_VISIBILITY_SQL
            + " AND v.id = ? LIMIT 1"
        )
        rows = self._database.fetch_all(
            statement, (*self._catalog_identity(principal), version_id)
        )
        return _entry(rows[0]) if rows else None

    def list_document_catalog(
        self, principal: Principal, query: CatalogQuery
    ) -> list[CatalogEntry]:
        """Fetch at most limit+1 visible latest revisions, without a tenant-wide count."""
        clauses = [
            DOCUMENT_VISIBILITY_SQL,
            """NOT EXISTS (SELECT 1 FROM document_versions newer
            WHERE newer.tenant_id = v.tenant_id AND newer.document_key = v.document_key
              AND newer.version > v.version)""",
        ]
        parameters = self._catalog_identity(principal)
        for column, value in (
            ("v.source_id", query.source_id),
            ("v.status", query.status),
            ("j.status", query.job_status),
        ):
            if value is not None:
                clauses.append(f"{column} = ?")
                parameters.append(value)
        if query.source_category is not None:
            operator = "=" if query.source_category == "databases" else "<>"
            clauses.append(
                "EXISTS (SELECT 1 FROM data_sources source WHERE source.id = v.source_id "
                f"AND source.tenant_id = v.tenant_id AND source.kind {operator} 'database')"
            )
        if query.after_key is not None:
            clauses.append(f"v.document_key COLLATE {self._catalog_collation} > ?")
            parameters.append(query.after_key)
        if query.query is not None:
            clauses.append(
                f"({self._catalog_contains}(v.name, ?) > 0 OR {self._catalog_contains}(v.document_key, ?) > 0)"
            )
            parameters.extend([query.query, query.query])
        statement = (
            _SELECT.replace("__QUALITY_STATUS__", self._catalog_quality)
            + " AND ".join(clauses)
            + f" ORDER BY v.document_key COLLATE {self._catalog_collation} LIMIT ?"
        )
        return [
            _entry(row)
            for row in self._database.fetch_all(
                statement, (*parameters, query.limit + 1)
            )
        ]

    def list_version_catalog(
        self,
        principal: Principal,
        document_key: str,
        *,
        before_version: int | None = None,
        limit: int = 50,
    ) -> list[CatalogEntry]:
        """Read bounded history with the same ACL predicate as current document listing."""
        validate_history(document_key, before_version, limit)
        clauses = [DOCUMENT_VISIBILITY_SQL, "v.document_key = ?"]
        parameters = self._catalog_identity(principal) + [document_key]
        if before_version is not None:
            clauses.append("v.version < ?")
            parameters.append(before_version)
        statement = (
            _SELECT.replace("__QUALITY_STATUS__", self._catalog_quality)
            + " AND ".join(clauses)
            + " ORDER BY v.version DESC LIMIT ?"
        )
        return [
            _entry(row)
            for row in self._database.fetch_all(statement, (*parameters, limit + 1))
        ]

    @staticmethod
    def _catalog_identity(principal):
        visibility = document_visibility_parameters(principal)
        # The last caller parameter belongs to the enterprise reader check only.
        return [*visibility[:-1], principal.tenant_id, *visibility]


def document_visibility_parameters(
    principal: Principal,
) -> tuple[int, str, str, str, str, str]:
    """Bind the tenant-local document read predicate for a trusted principal."""
    user_id = principal.user_id
    return int(principal.is_system), user_id, user_id, user_id, user_id, user_id


def _entry(row) -> CatalogEntry:
    job = None
    if row["job_id"] is not None:
        job = CatalogJob(
            row["job_id"],
            row["job_operation"],
            JobStatus(row["job_status"]),
            row["job_attempt"],
            datetime.fromisoformat(row["job_updated_at"]),
        )
    return CatalogEntry(
        row["id"],
        row["source_id"],
        row["document_key"],
        row["version"],
        row["name"],
        row["content_type"],
        DocumentStatus(row["status"]),
        datetime.fromisoformat(row["created_at"]),
        datetime.fromisoformat(row["published_at"]) if row["published_at"] else None,
        row["raw_object_id"],
        row["sha256"],
        row["original_size_bytes"],
        row["original_storage"],
        quality_status({"status": row["quality_status"]}),
        job,
        can_edit=bool(row["can_edit"]),
    )
