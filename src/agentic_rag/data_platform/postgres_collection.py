"""Capture a bounded CSV original from a deployment-owned PostgreSQL relation.

Use a dedicated login with SELECT on the intended table or view and its required
columns. The configured relation must have deterministic output and a stable,
unique, non-null sort key. PostgreSQL 12 or newer is required. Callers authorize
the configured source before collection and pass the original to file intake.
"""

import csv
import io
from dataclasses import dataclass, field
from itertools import chain
from typing import ClassVar

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from agentic_rag.data_platform.office_package import cell_text
from agentic_rag.data_platform.parsing import ParseLimits

_PARSE_LIMITS = ParseLimits()
_ERRORS = {
    "connection_failed": "Could not connect to the PostgreSQL collection source",
    "query_failed": "Could not read the configured PostgreSQL relation",
    "query_timeout": "PostgreSQL collection query exceeded its time limit",
    "row_limit": "PostgreSQL collection exceeds the row or cell limit",
    "byte_limit": "PostgreSQL collection exceeds the CSV byte limit",
    "character_limit": "PostgreSQL collection exceeds the parsed CSV character limit",
    "unstable_order": "PostgreSQL collection requires unique, non-null sort keys",
}


class PostgresCollectionError(RuntimeError):
    """Collection failed without a partial snapshot or driver diagnostics."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(_ERRORS[code])


@dataclass(frozen=True, slots=True)
class PostgresCollectionConfig:
    """Trusted deployment configuration for one fixed PostgreSQL table/view.

    Supply a DSN with a single explicit host, database and user. Use an ordered
    tuple of output columns and a nonempty subset as the ascending sort key.
    The PostgreSQL role controls authorizations, including any row policies.
    ``max_rows`` excludes the header. ``max_bytes`` includes it and CSV quoting.
    The file parser's row, column, cell and character limits also apply.
    Invalid configuration raises ValueError without printing settings.
    """

    dsn: str = field(repr=False)
    schema: str
    relation: str
    columns: tuple[str, ...]
    order_by: tuple[str, ...]
    connect_timeout_seconds: int = 5
    statement_timeout_ms: int = 10_000
    max_rows: int = 1_000
    max_bytes: int = 2 * 1024 * 1024

    def __post_init__(self) -> None:
        _validate_dsn(self.dsn)
        if not all(_is_identifier(value) for value in (self.schema, self.relation)):
            raise ValueError("Invalid PostgreSQL schema or relation identifier")
        if not _are_distinct_identifiers(self.columns, _PARSE_LIMITS.max_columns):
            raise ValueError("Invalid PostgreSQL collection columns")
        if not _are_distinct_identifiers(self.order_by, len(self.columns)) or not set(
            self.order_by
        ).issubset(self.columns):
            raise ValueError("Sort keys must be distinct configured output columns")
        for value, minimum, maximum in (
            (self.connect_timeout_seconds, 2, 60),
            (self.statement_timeout_ms, 1, 120_000),
            (self.max_rows, 1, _PARSE_LIMITS.max_rows - 1),
            (self.max_bytes, 1, _PARSE_LIMITS.max_bytes),
        ):
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError("Invalid PostgreSQL collection resource limit")


@dataclass(frozen=True, slots=True)
class PostgresCollectionSnapshot:
    """UTF-8 CSV original for ingest_file, with row count excluding the header.

    An empty source returns a header-only file with row_count=0. Raw CSV quotes
    all non-null values, so a quoted empty string differs from a bare SQL NULL.
    The current CSV parser renders both as empty cells. Formula-looking strings
    remain verbatim in this original and are parsed as text inside the platform.
    Treat the original as untrusted when opening it in spreadsheet software.
    """

    content: bytes = field(repr=False)
    row_count: int
    content_type: ClassVar[str] = "text/csv"


class PostgresCollectionAdapter:
    """Read one configured relation per call using a fresh, read-only session."""

    def __init__(self, config: PostgresCollectionConfig) -> None:
        self._config = config
        self._query = _build_query(config)
        self._max_rows = min(
            config.max_rows,
            _PARSE_LIMITS.max_cells // len(config.columns) - 1,
        )

    def capture(self) -> PostgresCollectionSnapshot:
        """Read a single PostgreSQL snapshot or raise a safe collection error.

        Uses one bounded SELECT and closes the independent connection before
        encoding the file. Does not persist bytes or start ingestion.
        """
        config = self._config
        failure = "connection_failed"
        try:
            with psycopg.connect(
                config.dsn,
                connect_timeout=config.connect_timeout_seconds,
                autocommit=True,
                client_encoding="UTF8",
                options=(
                    f"-c statement_timeout={config.statement_timeout_ms} "
                    "-c search_path=pg_catalog -c row_security=on "
                    "-c TimeZone=UTC -c DateStyle=ISO,YMD -c IntervalStyle=iso_8601 "
                    "-c extra_float_digits=3 -c bytea_output=hex -c lc_monetary=C"
                ),
            ) as connection:
                failure = "query_failed"
                with connection.transaction():
                    connection.execute(
                        "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
                    )
                    with connection.cursor(binary=True) as cursor:
                        cursor.execute(
                            self._query,
                            (self._max_rows + 1, self._max_rows, config.max_bytes),
                        )
                        result = cursor.fetchall()
        except psycopg.errors.QueryCanceled:
            failure = "query_timeout"
        except (psycopg.Error, OSError, UnicodeError):
            pass
        else:
            return _encode_snapshot(config, result)
        raise PostgresCollectionError(failure)


def _validate_dsn(dsn: str) -> None:
    if not isinstance(dsn, str) or not dsn.strip() or "\x00" in dsn:
        raise ValueError("PostgreSQL collection requires a valid DSN")
    try:
        params = conninfo_to_dict(dsn)
    except (psycopg.Error, UnicodeError):
        params = {}
    if (
        not all(params.get(key) for key in ("host", "dbname", "user"))
        or params.get("service")
        or any("," in params.get(key, "") for key in ("host", "hostaddr", "port"))
    ):
        raise ValueError(
            "PostgreSQL collection requires one explicit DSN target and user"
        )


def _is_identifier(value: str) -> bool:
    # The default PostgreSQL build truncates identifiers longer than 63 bytes.
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        return False
    try:
        return len(value.encode("utf-8")) <= 63
    except UnicodeError:
        return False


def _are_distinct_identifiers(values: tuple[str, ...], limit: int) -> bool:
    return (
        isinstance(values, tuple)
        and 0 < len(values) <= limit
        and all(_is_identifier(value) for value in values)
        and len(set(values)) == len(values)
    )


def _build_query(config: PostgresCollectionConfig) -> sql.Composed:
    # Qualify every column so a missing column cannot resolve to the whole row.
    source_columns = [sql.Identifier("source", name) for name in config.columns]
    source_order = [sql.Identifier("source", name) for name in config.order_by]
    columns = [sql.Identifier("bounded", name) for name in config.columns]
    order_keys = [sql.Identifier("bounded", name) for name in config.order_by]
    return sql.SQL(
        """
        WITH bounded AS MATERIALIZED (
            SELECT {source_columns} FROM {relation} AS source
            ORDER BY {source_order} LIMIT %s
        ), projected AS MATERIALIZED (
            SELECT row_number() OVER sorted AS ordinal,
                   rank() OVER sorted AS sort_rank,
                   {has_key} AS has_key,
                   ARRAY[{text_cells}] AS cells
            FROM bounded WINDOW sorted AS (ORDER BY {ordering})
        ), checks AS (
            SELECT CASE
                WHEN count(*) > %s THEN 'row_limit'
                WHEN NOT coalesce(bool_and(has_key AND ordinal = sort_rank), true)
                    THEN 'unstable_order'
                WHEN coalesce(sum((
                    SELECT sum(octet_length(convert_to(cell, 'UTF8')))
                    FROM unnest(cells) AS items(cell)
                )), 0) > %s THEN 'byte_limit'
                ELSE NULL
            END AS error
            FROM projected
        )
        SELECT checks.error, projected.cells
        FROM checks LEFT JOIN projected ON checks.error IS NULL
        ORDER BY projected.ordinal
        """
    ).format(
        source_columns=sql.SQL(", ").join(source_columns),
        source_order=sql.SQL(", ").join(source_order),
        relation=sql.Identifier(config.schema, config.relation),
        ordering=sql.SQL(", ").join(order_keys),
        has_key=sql.SQL(" AND ").join(
            sql.SQL("{} IS NOT NULL").format(key) for key in order_keys
        ),
        text_cells=sql.SQL(", ").join(
            sql.SQL("{}::pg_catalog.text").format(column) for column in columns
        ),
    )


def _encode_snapshot(
    config: PostgresCollectionConfig,
    result: list[tuple[str | None, list[str | None] | None]],
) -> PostgresCollectionSnapshot:
    error = result[0][0]
    if error is not None:
        raise PostgresCollectionError(error)
    output = io.BytesIO()
    line = io.StringIO(newline="")
    writer = csv.writer(line, lineterminator="\n", quoting=csv.QUOTE_NOTNULL)
    rows = (cells for _, cells in result if cells is not None)
    characters = 0
    for row_count, row in enumerate(chain((config.columns,), rows)):
        characters += sum(
            len(f"C{index}={cell_text(value if value is not None else '')}")
            for index, value in enumerate(row, 1)
        ) + 3 * (len(row) - 1)
        if characters > _PARSE_LIMITS.max_chars:
            raise PostgresCollectionError("character_limit")
        writer.writerow(row)
        encoded = line.getvalue().encode("utf-8")
        if output.tell() + len(encoded) > config.max_bytes:
            raise PostgresCollectionError("byte_limit")
        output.write(encoded)
        line.seek(0)
        line.truncate()
    return PostgresCollectionSnapshot(output.getvalue(), row_count)
