"""Native PostgreSQL publication rollback/concurrency/restart acceptance.

stdin JSON contains only database_url. Use an operator-owned disposable test
database. Creates one random tenant, deletes only its rows, never starts Docker,
calls a model or performs HTTP publication. stdout contains no credentials.
"""

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from uuid import uuid4

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.contracts import SourceKind
from agentic_rag.data_platform.processing import InMemoryIndexPublisher
from agentic_rag.data_platform.publication_contracts import (
    IndexPublication,
)
from agentic_rag.data_platform.publication_contracts import (
    PublicationStatus as State,
)
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.persistence.postgres import PostgresDatabase, PostgresDataPlatformStore


def require(condition):
    """Reject an unmet invariant without returning stored bodies or credentials."""
    if not condition:
        raise AssertionError("Publication storage acceptance condition failed")


def verify(config, checks):
    """Exercise four actual PG connections sharing one immutable publication."""
    require(type(config) is dict and set(config) == {"database_url"})
    require(isinstance(config["database_url"], str) and config["database_url"])
    databases = []
    tenant = "publication-acceptance-" + uuid4().hex
    try:
        databases.extend(PostgresDatabase(config["database_url"]) for _ in range(4))
        stores = [PostgresDataPlatformStore(database) for database in databases]
        service = DataPlatformService(stores[0], InMemoryIndexPublisher())
        owner = Principal(tenant, "synthetic-owner")
        source = service.register_source(
            owner, name="Publication acceptance", kind=SourceKind.FILE
        )
        version, _ = service.ingest_text(
            owner,
            source_id=source.id,
            document_key="report",
            name="report.txt",
            text="Synthetic bounded financial disclosure for publication storage.",
        )
        intent = IndexPublication(
            version.id,
            tenant,
            source.id,
            "report",
            owner.user_id,
            "synthetic-upstream-owner",
            "native-acceptance",
            "nex-" + version.id,
            "nex-" + version.id,
            "1" * 64,
            ("chunk_a", "chunk_b"),
        )

        def plan(index):
            candidate = replace(intent, payload_sha256=str(index + 1) * 64)
            try:
                stores[index].save_publication(candidate)
                return candidate
            except ValueError:
                return None

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(plan, range(4)))
        winners = [item for item in results if item is not None]
        require(len(winners) == 1)
        intent = winners[0]
        require(
            stores[0].get_publication(tenant, version.id, intent.store_id) == intent
        )
        checks["conflicting_concurrent_plans_have_one_winner"] = True
        try:
            with databases[0].document_transaction(tenant, "report"):
                stores[0].save_publication(replace(intent, status=State.CREATING))
                raise RuntimeError("Synthetic transaction interruption")
        except RuntimeError:
            pass
        require(
            stores[1].get_publication(tenant, version.id, intent.store_id) == intent
        )
        checks["outer_rollback_does_not_advance_intent"] = True
        current = intent
        for state, fields in (
            (State.CREATING, {}),
            (State.KB_READY, {"kb_id": "kb_acceptance"}),
            (State.PUSHING, {}),
            (
                State.SUBMITTED,
                {"record_id": "record_acceptance", "content_rev": "2" * 16},
            ),
        ):
            current = replace(current, status=state, **fields)
            stores[0].save_publication(current)
        databases[0].close()
        databases[0] = PostgresDatabase(config["database_url"])
        stores[0] = PostgresDataPlatformStore(databases[0])
        require(
            stores[0].get_record_publication(
                tenant, "record_acceptance", intent.store_id
            )
            == current
        )
        checks["native_receipt_survives_connection_restart"] = True
        require(
            stores[0].get_record_publication(
                "foreign", "record_acceptance", intent.store_id
            )
            is None
        )
        require(
            stores[0].get_record_publication(
                tenant, "record_acceptance", "foreign-store"
            )
            is None
        )
        checks["tenant_and_backend_resolution_are_isolated"] = True
        for state in (State.DELETING, State.DELETED):
            current = replace(current, status=state)
            stores[0].save_publication(current)
        try:
            stores[1].save_publication(replace(current, status=State.INDEXED))
        except ValueError:
            checks["deleted_publication_cannot_revive"] = True
        else:
            require(False)
        require(
            stores[2].get_publication(tenant, version.id, intent.store_id) == current
        )
        checks["all_connections_observe_terminal_receipt"] = True
    finally:
        if databases:
            try:
                with databases[0].document_transaction(tenant, "cleanup"):
                    for table in (
                        "index_publications",
                        "chunks",
                        "resource_access_events",
                        "resource_grants",
                        "resource_policies",
                        "lineage_events",
                        "processing_jobs",
                        "document_versions",
                        "raw_objects",
                        "data_sources",
                    ):
                        databases[0].execute(
                            f"DELETE FROM {table} WHERE tenant_id = ?", (tenant,)
                        )
                checks["only_synthetic_tenant_rows_removed"] = True
            finally:
                for database in databases:
                    database.close()


if __name__ == "__main__":
    checks = {}
    try:
        require(len(sys.argv) == 1)
        verify(json.loads(sys.stdin.readline()), checks)
    except Exception as error:  # noqa: BLE001 - no private provider diagnostics
        checks["completed"] = False
        error_type = type(error).__name__
    else:
        checks["completed"] = True
        error_type = None
    report = {"passed": all(checks.values()), "checks": checks}
    if error_type:
        report["error_type"] = error_type
    print(json.dumps(report))
    sys.exit(0 if report["passed"] else 1)
