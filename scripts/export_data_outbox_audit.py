"""Export one tenant's outbox and lineage using operator database credentials.

Run with the backend package importable. Send one UTF-8 JSON line on stdin
with tenant_id, output_path, and exactly one of database_url (PostgreSQL DSN)
or database_path (SQLite file). Optional keys are batch_size (1–1000, default
512) and max_data_bytes (a positive limit across both NDJSON entries).

The destination must be a new file in an existing, operator-owned parent
directory. Restrict the parent directory ACL to authorized operators before
running. Both the temporary and final archive contain raw records and use the
same directory. The filesystem must support hard links (e.g. NTFS or POSIX).
Use a PostgreSQL role with schema USAGE and SELECT on processing_outbox,
lineage_events, and processing_outbox_archive if deployed. For SQLite use
read access to the database file. Stdout contains one
JSON status with counts. Exit status is 0 on publication or 1 on error.
"""

import json
import sys

from agentic_rag.persistence.outbox_audit import export_outbox_audit

_MAX_CONFIGURATION_BYTES = 65_536


def main() -> int:
    """Read one bounded configuration line and emit a credential-free status."""
    try:
        line = sys.stdin.buffer.readline(_MAX_CONFIGURATION_BYTES + 1)
        if len(line) > _MAX_CONFIGURATION_BYTES:
            raise ValueError("Export configuration is too large")
        configuration = json.loads(line)
        manifest = export_outbox_audit(**configuration)
        status = {
            "passed": True,
            "format_version": manifest["format_version"],
            "row_counts": {
                name.removesuffix(".ndjson"): entry["row_count"]
                for name, entry in manifest["entries"].items()
            },
        }
    except Exception as exc:  # noqa: BLE001 - never echo credential-bearing errors
        status = {"passed": False, "error_type": type(exc).__name__}
    print(json.dumps(status))
    return 0 if status["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
