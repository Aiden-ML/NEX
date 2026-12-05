"""Dry-run or initialize exact legacy resource ACLs using operator DB credentials.

Read JSON on stdin: database_url or database_path, tenant_id, source_id, owner_id,
operator_id, optional document_keys and apply (default False). Never provide a
public HTTP wrapper. Database access is the operator authorization boundary.
Existing owners are never replaced; credentials and resource content stay private.
"""

import json
import sys

from agentic_rag.data_platform.access_bootstrap import bootstrap_resource_access
from agentic_rag.persistence.postgres import PostgresDatabase, PostgresDataPlatformStore
from agentic_rag.persistence.sqlite import SQLiteDatabase, SQLiteDataPlatformStore

if __name__ == "__main__":
    database = None
    try:
        configuration = json.loads(sys.stdin.readline())
        if bool(configuration.get("database_url")) == bool(
            configuration.get("database_path")
        ):
            raise ValueError("Provide exactly one database location")
        if configuration.get("database_url"):
            database = PostgresDatabase(configuration["database_url"])
            store = PostgresDataPlatformStore(database)
        else:
            database = SQLiteDatabase(configuration["database_path"])
            store = SQLiteDataPlatformStore(database)
        result = bootstrap_resource_access(
            store,
            tenant_id=configuration["tenant_id"],
            source_id=configuration["source_id"],
            owner_id=configuration["owner_id"],
            operator_id=configuration["operator_id"],
            document_keys=tuple(configuration.get("document_keys", ())),
            apply=configuration.get("apply", False),
        )
        report = {"passed": True, **result}
    except Exception as exc:  # noqa: BLE001 - never echo credential-bearing errors
        report = {"passed": False, "error_type": type(exc).__name__}
    finally:
        if database is not None:
            database.close()
    print(json.dumps(report))
    sys.exit(0 if report["passed"] else 1)
