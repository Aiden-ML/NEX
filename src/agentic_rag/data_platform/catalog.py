"""Authorized catalog navigation over bounded metadata projections."""

from typing import TYPE_CHECKING

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.catalog_contracts import (
    CatalogPage,
    CatalogQuery,
    VersionPage,
    validate_revision_page,
)

if TYPE_CHECKING:
    from agentic_rag.data_platform.store import DataPlatformStore


class DataCatalog:
    """Read current metadata without loading original or processed document bodies."""

    def __init__(self, store: "DataPlatformStore") -> None:
        self.store = store

    def documents(
        self, principal: Principal, query: CatalogQuery | None = None
    ) -> CatalogPage:
        """List visible latest revisions; all cursor values originate in visible rows.

        Filters and ACLs are applied before the bounded store read. This is a
        live keyset page, not a stable snapshot or a tenant-wide count.
        """
        query = query or CatalogQuery()
        selected = self.store.list_document_catalog(principal, query)
        items = tuple(selected[: query.limit])
        return CatalogPage(
            items, items[-1].document_key if len(selected) > query.limit else None
        )

    def versions(
        self,
        principal: Principal,
        version_id: str,
        *,
        before_version: int | None = None,
        limit: int = 50,
    ) -> VersionPage:
        """Page one authorized logical document's history, including deleted versions.

        Unknown, foreign and hidden anchor IDs raise KeyError without exposing
        their existence.
        A permission change between anchor read and query is checked again by
        storage before returning any revision. Newer inserts do not shift offsets.
        """
        validate_revision_page(before_version, limit)
        anchor = self.store.get_catalog_entry(principal, version_id)
        if anchor is None:
            raise KeyError(version_id)
        selected = self.store.list_version_catalog(
            principal, anchor.document_key, before_version=before_version, limit=limit
        )
        items = tuple(selected[:limit])
        return VersionPage(items, items[-1].version if len(selected) > limit else None)
