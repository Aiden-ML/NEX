"""Explicit operator-controlled bootstrap for legacy resources without ACLs.

This module is intentionally absent from HTTP routes. It uses database-operator
privileges, exact source/document identifiers and an explicitly selected owner.
Existing ownership cannot be changed. Dry-run is the default in the CLI.
"""

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.access import ResourceAccessControl, resource_identity
from agentic_rag.data_platform.store import DataPlatformStore


def bootstrap_resource_access(
    store: DataPlatformStore,
    *,
    tenant_id: str,
    source_id: str,
    owner_id: str,
    operator_id: str,
    document_keys: tuple[str, ...] = (),
    apply: bool = False,
) -> dict:
    """Plan or atomically initialize missing policies for exact legacy resources.

    Existing policies with a different owner or parent raise ValueError before
    commit. Every selected document must exist and every version must belong to
    this source. No bodies, credentials, grants or raw objects are read/changed.
    apply=True commits policy creation and audit together; False changes nothing.
    """
    if not all(
        isinstance(value, str)
        and value.strip() == value
        and value
        and len(value) <= 256
        for value in (tenant_id, source_id, owner_id, operator_id)
    ):
        raise ValueError(
            "Explicit tenant, source, owner and operator identities are required"
        )
    if type(apply) is not bool:
        raise ValueError("Bootstrap apply must be a boolean")
    if (
        not isinstance(document_keys, (tuple, list))
        or len(document_keys) > 1000
        or any(
            not isinstance(key, str) or not key.strip() or len(key) > 500
            for key in document_keys
        )
    ):
        raise ValueError("Provide at most 1000 explicit, bounded document keys")
    principal = Principal(tenant_id, operator_id)
    access = ResourceAccessControl(store)
    with (
        store.document_guard(tenant_id, source_id),
        store.document_transaction(tenant_id, source_id, require_outermost=True),
    ):
        source = store.get_source(tenant_id, source_id)
        resources = [source]
        for key in dict.fromkeys(document_keys):
            versions = store.list_versions(tenant_id, key)
            if not versions:
                raise KeyError("Selected document key does not exist")
            if any(version.source_id != source_id for version in versions):
                raise ValueError("Selected document has a different parent source")
            resources.append(versions[-1])
        missing = []
        for resource in resources:
            kind, resource_id = resource_identity(resource)
            policy = store.get_resource_policy(tenant_id, kind, resource_id)
            if policy is None:
                missing.append(resource)
            elif policy.owner_id != owner_id or (
                kind == "document" and policy.parent_source_id != source_id
            ):
                raise ValueError("Existing resource ownership cannot be replaced")
        if apply:
            for resource in missing:
                access.create(principal, resource, legacy=True, owner_id=owner_id)
        return {
            "applied": apply,
            "selected_resources": len(resources),
            "missing_policies": len(missing),
        }
