"""Persist semantic definitions and aggregate complete bounded PostgreSQL snapshots."""

import csv
import hashlib
import io
import json
from decimal import Decimal, InvalidOperation, localcontext
from time import time
from uuid import uuid4

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.access_contracts import AccessRole
from agentic_rag.runtime.database_connections import (
    DatabaseConfigurationChanged,
    DatabaseConnections,
)


class SemanticConflict(ValueError):
    """A model was edited while a client was saving or querying it."""


def _metric_value(metric: dict, members: list[dict]) -> str | None:
    """Count rows or aggregate bounded decimals; averages use 128 significant digits."""
    if metric["operation"] == "count":
        return str(len(members))
    numbers = []
    for record in members:
        raw = record[metric["column"]]
        if not raw.strip():
            continue
        if len(raw) > 100:
            raise ValueError("Metric numeric value exceeds the supported range")
        try:
            value = Decimal(raw)
        except InvalidOperation as error:
            raise ValueError("Metric column contains non-numeric values") from error
        if (
            not value.is_finite()
            or len(value.as_tuple().digits) > 28
            or abs(value.adjusted()) > 28
        ):
            raise ValueError("Metric numeric value exceeds the supported range")
        numbers.append(value)
    if not numbers:
        return None
    with localcontext() as context:
        context.prec = 128
        operation = metric["operation"]
        if operation == "sum":
            result = sum(numbers, Decimal(0))
        elif operation == "avg":
            result = sum(numbers, Decimal(0)) / len(numbers)
        elif operation == "min":
            result = min(numbers)
        else:
            result = max(numbers)
    return format(result, "f")


class SemanticModels:
    """Use source ACLs and the existing bounded SELECT-only capture for every query.

    The native engine aggregates the entire configured relation only when its
    snapshot fits the connection's row/byte limits. Limit failures never become
    partial totals. Cached results are short lived, revision bound and still
    require current source access. No arbitrary SQL or user credentials are accepted.
    """

    def __init__(self, database, connections: DatabaseConnections):
        self.db, self.connections = database, connections
        database.execute("""CREATE TABLE IF NOT EXISTS semantic_models (
            id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, source_id TEXT NOT NULL,
            definition TEXT NOT NULL, enabled INTEGER NOT NULL, revision INTEGER NOT NULL,
            updated_at DOUBLE PRECISION NOT NULL)""")
        database.execute("""CREATE TABLE IF NOT EXISTS semantic_cache (
            model_id TEXT NOT NULL, cache_key TEXT NOT NULL, result TEXT NOT NULL,
            created_at DOUBLE PRECISION NOT NULL, PRIMARY KEY(model_id,cache_key))""")

    def _model(self, principal: Principal, model_id: str, role=AccessRole.READER):
        row = self.db.fetch_one(
            "SELECT * FROM semantic_models WHERE tenant_id=? AND id=?",
            (principal.tenant_id, model_id),
        )
        self.connections.authorize_source(principal, row["source_id"], role)
        return row

    def _public(self, principal, row) -> dict:
        try:
            self.connections.authorize_source(
                principal, row["source_id"], AccessRole.MANAGER
            )
            manage = True
        except PermissionError:
            manage = False
        return {
            "id": row["id"],
            "source_id": row["source_id"],
            "definition": json.loads(row["definition"]),
            "enabled": bool(row["enabled"]),
            "revision": row["revision"],
            "updated_at": row["updated_at"],
            "can_manage": manage,
            "engine": "native_postgresql_snapshot",
        }

    def list(self, principal: Principal) -> list[dict]:
        """List definitions only while the current account can read their source."""
        output = []
        for row in self.db.fetch_all(
            "SELECT * FROM semantic_models WHERE tenant_id=? ORDER BY updated_at DESC LIMIT 200",
            (principal.tenant_id,),
        ):
            try:
                self.connections.authorize_source(
                    principal, row["source_id"], AccessRole.READER
                )
                output.append(self._public(principal, row))
            except (KeyError, PermissionError):
                continue
        return output

    def save(
        self,
        principal: Principal,
        source_id: str,
        definition: dict,
        enabled: bool,
        model_id: str | None = None,
        revision: int | None = None,
    ) -> dict:
        """Save manager-owned definitions with optimistic concurrency and fixed allowed columns."""
        self.connections.authorize_source(principal, source_id, AccessRole.MANAGER)
        _, config = self.connections.store.load(principal.tenant_id, source_id)
        columns = set(config["columns"])
        dimensions = definition["dimensions"]
        metrics = definition["metrics"]
        if len(set(dimensions)) != len(dimensions) or not set(dimensions).issubset(
            columns
        ):
            raise ValueError("Dimensions must be distinct configured columns")
        if len({metric["name"] for metric in metrics}) != len(metrics):
            raise ValueError("Metric names must be distinct")
        if set(dimensions) & {metric["name"] for metric in metrics}:
            raise ValueError("Metric names must differ from dimension names")
        for metric in metrics:
            if metric["operation"] not in {"count", "sum", "avg", "min", "max"}:
                raise ValueError("Unsupported aggregate operation")
            if metric["operation"] != "count" and metric.get("column") not in columns:
                raise ValueError("Metrics must use configured columns")
        model_id = model_id or f"semantic_{uuid4().hex}"
        with self.db.document_transaction(principal.tenant_id, model_id):
            if revision is not None:
                previous = self._model(principal, model_id, AccessRole.MANAGER)
                if (
                    previous["source_id"] != source_id
                    or previous["revision"] != revision
                ):
                    raise SemanticConflict("Model changed; reload before saving")
                self.db.execute(
                    "UPDATE semantic_models SET definition=?,enabled=?,revision=revision+1,updated_at=? WHERE id=?",
                    (json.dumps(definition), int(enabled), time(), model_id),
                )
                self.db.execute(
                    "DELETE FROM semantic_cache WHERE model_id=?", (model_id,)
                )
            else:
                self.db.execute(
                    "INSERT INTO semantic_models(id,tenant_id,source_id,definition,enabled,revision,updated_at) VALUES (?,?,?,?,?,1,?)",
                    (
                        model_id,
                        principal.tenant_id,
                        source_id,
                        json.dumps(definition),
                        int(enabled),
                        time(),
                    ),
                )
            return self._public(principal, self._model(principal, model_id))

    async def query(
        self,
        principal: Principal,
        model_id: str,
        filters: dict[str, str],
        refresh: bool = False,
    ) -> dict:
        """Return grouped exact decimals from a fresh complete capture or valid cached aggregate.

        Rechecks permission, model and connection revisions before exposing a
        result, including cache hits. Non-numeric metric values reject the query.
        Numeric values are serialized as strings to preserve decimal precision.
        """
        model = self._model(principal, model_id)
        if not model["enabled"]:
            raise PermissionError("Semantic model is paused")
        revision, config = self.connections.store.load(
            principal.tenant_id, model["source_id"]
        )
        if not set(filters).issubset(config["columns"]):
            raise ValueError("Filters must use configured columns")
        definition = json.loads(model["definition"])
        required = set(definition["dimensions"]) | {
            metric["column"]
            for metric in definition["metrics"]
            if metric["operation"] != "count"
        }
        if not required.issubset(config["columns"]):
            raise ValueError("Model columns no longer match the database connection")
        key = hashlib.sha256(
            json.dumps([model["revision"], revision, filters], sort_keys=True).encode()
        ).hexdigest()
        cache = self.db.fetch_all(
            "SELECT result,created_at FROM semantic_cache WHERE model_id=? AND cache_key=?",
            (model_id, key),
        )
        if not refresh and cache and time() - cache[0]["created_at"] < 60:
            self._verify(principal, model, revision)
            return json.loads(cache[0]["result"]) | {"cache_hit": True}
        snapshot = await self.connections.capture(
            principal, model["source_id"], expected_revision=revision
        )
        reader = csv.DictReader(io.StringIO(snapshot.content.decode("utf-8")))
        records = list(reader)
        groups: dict[tuple, list[dict]] = {}
        matched = 0
        for record in records:
            if not all(
                record.get(column) == value for column, value in filters.items()
            ):
                continue
            matched += 1
            group = tuple(record[column] for column in definition["dimensions"])
            groups.setdefault(group, []).append(record)
        if not groups and not definition["dimensions"]:
            groups[()] = []
        rows = []
        for dimensions, members in sorted(groups.items()):
            output = dict(zip(definition["dimensions"], dimensions, strict=True))
            for metric in definition["metrics"]:
                output[metric["name"]] = _metric_value(metric, members)
            rows.append(output)
        result = {
            "model_id": model_id,
            "engine": "native_postgresql_snapshot",
            "columns": [
                *definition["dimensions"],
                *[metric["name"] for metric in definition["metrics"]],
            ],
            "rows": rows,
            "source_rows": len(records),
            "matched_rows": matched,
            "read_only": True,
            "complete": True,
            "cache_hit": False,
            "computed_at": time(),
            "revision": model["revision"],
            "decimal_precision": 128,
        }
        with self.db.document_transaction(principal.tenant_id, model_id):
            self._verify(principal, model, revision)
            self.db.execute("DELETE FROM semantic_cache WHERE model_id=?", (model_id,))
            self.db.execute(
                "INSERT INTO semantic_cache(model_id,cache_key,result,created_at) VALUES (?,?,?,?)",
                (model_id, key, json.dumps(result), time()),
            )
        return result

    def _verify(self, principal, model, connection_revision):
        current = self._model(principal, model["id"])
        latest, _ = self.connections.store.load(principal.tenant_id, model["source_id"])
        if current["revision"] != model["revision"] or not current["enabled"]:
            raise SemanticConflict("Semantic model changed during query")
        if latest != connection_revision:
            raise DatabaseConfigurationChanged(
                "Database configuration changed during query"
            )
