"""Locked reference catalog; SQL adapters perform equivalent filtering in SQL."""

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.access_contracts import AccessRole
from agentic_rag.data_platform.catalog_contracts import (
    CatalogEntry,
    CatalogJob,
    CatalogQuery,
    quality_status,
    validate_history,
)
from agentic_rag.data_platform.contracts import SourceKind
from agentic_rag.data_platform.original_contracts import OriginalStatus


class MemoryCatalogMixin:
    """Project body-free entries from the host's existing dictionaries and lock."""

    def get_catalog_entry(
        self, principal: Principal, version_id: str
    ) -> CatalogEntry | None:
        """Return authorized metadata only; absent, foreign and hidden IDs return None."""
        from agentic_rag.data_platform.access import ResourceAccessControl

        with self._lock:
            version = self.versions.get(version_id)
            if version is None or version.tenant_id != principal.tenant_id:
                return None
            role = ResourceAccessControl(self).role(principal, version)
            if role is None:
                return None
            return self._catalog_entry(version, role)

    def list_document_catalog(
        self, principal: Principal, query: CatalogQuery
    ) -> list[CatalogEntry]:
        """Return at most limit+1 visible latest entries, ordered by logical key."""
        from agentic_rag.data_platform.access import ResourceAccessControl

        access = ResourceAccessControl(self)
        with self._lock:
            latest = {}
            for version in self.versions.values():
                if version.tenant_id != principal.tenant_id:
                    continue
                previous = latest.get(version.document_key)
                if previous is None or previous.version < version.version:
                    latest[version.document_key] = version
            entries = []
            for key, version in sorted(latest.items()):
                if query.after_key is not None and key <= query.after_key:
                    continue
                if query.source_id is not None and version.source_id != query.source_id:
                    continue
                if query.status is not None and version.status != query.status:
                    continue
                if query.query is not None and not (
                    query.query in key or query.query in version.name
                ):
                    continue
                role = access.role(principal, version)
                if role is None:
                    continue
                if query.source_category is not None:
                    source = self.sources.get(version.source_id)
                    if source is None or source.tenant_id != principal.tenant_id:
                        continue
                    if (source.kind == SourceKind.DATABASE) != (
                        query.source_category == "databases"
                    ):
                        continue
                entry = self._catalog_entry(version, role)
                if query.job_status is not None and (
                    entry.job is None or entry.job.status != query.job_status
                ):
                    continue
                entries.append(entry)
                if len(entries) > query.limit:
                    break
            return entries

    def list_version_catalog(
        self,
        principal: Principal,
        document_key: str,
        *,
        before_version: int | None = None,
        limit: int = 50,
    ) -> list[CatalogEntry]:
        """Return at most limit+1 authorized revisions, including deleted revisions."""
        from agentic_rag.data_platform.access import ResourceAccessControl

        validate_history(document_key, before_version, limit)
        access = ResourceAccessControl(self)
        with self._lock:
            versions = reversed(self.list_versions(principal.tenant_id, document_key))
            entries = []
            for version in versions:
                if before_version is not None and version.version >= before_version:
                    continue
                role = access.role(principal, version)
                if role is None:
                    continue
                entries.append(self._catalog_entry(version, role))
                if len(entries) > limit:
                    break
            return entries

    def _catalog_entry(self, version, role: AccessRole) -> CatalogEntry:
        raw = self.raw_objects.get(version.raw_object_id)
        if raw and (
            raw.tenant_id != version.tenant_id or raw.source_id != version.source_id
        ):
            raw = None
        upload = self.get_original_upload(version.tenant_id, version.raw_object_id)
        storage, size = "unavailable", None
        if raw is not None:
            if upload is None:
                storage, size = "inline", len(raw.content)
            elif (
                upload.status == OriginalStatus.COMMITTED
                and upload.sha256 == raw.sha256
                and upload.source_id == raw.source_id
            ):
                storage, size = "remote", upload.size_bytes
        jobs = [
            job
            for job in self.jobs.values()
            if job.tenant_id == version.tenant_id and job.resource_id == version.id
        ]
        job = max(jobs, key=lambda item: (item.created_at, item.id), default=None)
        summary = (
            CatalogJob(job.id, job.operation, job.status, job.attempt, job.updated_at)
            if job
            else None
        )
        return CatalogEntry(
            version.id,
            version.source_id,
            version.document_key,
            version.version,
            version.name,
            version.content_type,
            version.status,
            version.created_at,
            version.published_at,
            version.raw_object_id,
            raw.sha256 if raw else None,
            size,
            storage,
            quality_status(dict(version.cleaning_report)),
            summary,
            can_edit=role in {AccessRole.EDITOR, AccessRole.MANAGER},
        )
