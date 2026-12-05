"""Preview or archive superseded delivery attempts for one tenant.

Pass one UTF-8 JSON line on stdin with tenant_id, before (ISO 8601 with a
timezone), and exactly one of database_url or database_path. Optional limit
bounds the batch, and apply=true moves eligible rows. Use a platform database
whose schema has already migrated. The command emits counts or a safe error
type and does not operate on Redis.
"""

import json
import sys
from contextlib import closing
from datetime import datetime

from agentic_rag.persistence.postgres import PostgresDatabase, PostgresDataPlatformStore
from agentic_rag.persistence.sqlite import SQLiteDatabase, SQLiteDataPlatformStore

_MAX_CONFIGURATION_BYTES = 65_536
_REQUIRED_KEYS = {"tenant_id", "before"}
_OPTIONAL_KEYS = {"database_url", "database_path", "limit", "apply"}


def archive_batch(configuration: dict) -> dict[str, int]:
    """Preview one batch or move it atomically per row in an existing database."""
    if (
        not isinstance(configuration, dict)
        or not _REQUIRED_KEYS.issubset(configuration)
        or configuration.keys() - (_REQUIRED_KEYS | _OPTIONAL_KEYS)
    ):
        raise ValueError("Invalid outbox archive configuration")
    database_url = configuration.get("database_url")
    database_path = configuration.get("database_path")
    if (database_url is None) == (database_path is None):
        raise ValueError("Provide exactly one database location")
    cutoff = datetime.fromisoformat(configuration["before"])
    if cutoff.utcoffset() is None:
        raise ValueError("Provide a cutoff with a UTC offset")
    apply = configuration.get("apply", False)
    if type(apply) is not bool:
        raise TypeError("Apply must be a boolean")
    if database_url is not None:
        database = PostgresDatabase(database_url, initialize_schema=False)
        store_type = PostgresDataPlatformStore
    else:
        database = SQLiteDatabase(database_path, initialize_schema=False)
        store_type = SQLiteDataPlatformStore
    with closing(database):
        result = store_type(database).archive_delivered_outbox(
            configuration["tenant_id"],
            before=cutoff,
            limit=configuration.get("limit", 32),
            apply=apply,
        )
    return {"selected": result.selected, "moved": result.moved}


def main() -> int:
    """Read bounded JSON and keep credentials and row values out of stdout."""
    try:
        line = sys.stdin.buffer.readline(_MAX_CONFIGURATION_BYTES + 1)
        if len(line) > _MAX_CONFIGURATION_BYTES:
            raise ValueError("Outbox archive configuration exceeds its size limit")
        status = {"passed": True, **archive_batch(json.loads(line))}
    except Exception as error:  # noqa: BLE001 - diagnostics may include database credentials
        status = {"passed": False, "error_type": type(error).__name__}
    print(json.dumps(status))
    return 0 if status["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
