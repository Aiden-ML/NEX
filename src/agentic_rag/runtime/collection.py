"""Load trusted per-source readers without taking destinations from API data."""

import hashlib
import json
from dataclasses import asdict
from functools import partial
from pathlib import Path

from starlette.concurrency import run_in_threadpool

from agentic_rag.data_platform.collection_service import (
    ConditionalSourceReader,
    SourceCollectionBinding,
)
from agentic_rag.data_platform.contracts import SourceKind
from agentic_rag.data_platform.csv_page_bundle import (
    CSV_PAGE_BUNDLE_TYPE,
    build_csv_page_bundle,
)
from agentic_rag.data_platform.http_collection import (
    HttpCollectionConfig,
    HttpCollectionError,
    HttpDocumentCollector,
)
from agentic_rag.data_platform.http_pagination import (
    HttpCsvPaginationConfig,
    fetch_csv_pages,
)
from agentic_rag.data_platform.postgres_collection import (
    PostgresCollectionAdapter,
    PostgresCollectionConfig,
)


def load_collections(path: str) -> dict[tuple[str, str], SourceCollectionBinding]:
    """Read a bounded JSON list of unique tenant/source collection bindings.

    Deployment configuration supplies the source kind, snapshot display name,
    target URL, expected input MIME and optional bearer credential. Parse
    failures never expose details of the file or a provider location.
    """
    try:
        with Path(path).open(encoding="utf-8") as source:
            raw = source.read(1_048_577)
        if len(raw) > 1_048_576:
            raise ValueError
        items = json.loads(raw)
        if not isinstance(items, list) or not 1 <= len(items) <= 2_000:
            raise ValueError
        return _build_bindings(items)
    except (OSError, TypeError, ValueError):
        raise ValueError("Invalid source collection bindings") from None


def _build_bindings(items):
    collector = HttpDocumentCollector()
    bindings = {}
    for item in items:
        if not isinstance(item, dict):
            raise TypeError
        kind = SourceKind(item.get("kind"))
        driver = "postgres" if kind == SourceKind.DATABASE else "http"
        if set(item) != {"tenant_id", "source_id", "kind", "name", driver}:
            raise ValueError
        key = item["tenant_id"], item["source_id"]
        if (
            any(not _valid_text(part, 256) for part in key)
            or key in bindings
            or not _valid_text(item["name"], 500)
        ):
            raise ValueError
        if kind == SourceKind.DATABASE:
            config = item[driver]
            if not isinstance(config, dict) or any(
                not isinstance(config.get(key), list) for key in ("columns", "order_by")
            ):
                raise ValueError
            adapter = PostgresCollectionAdapter(
                PostgresCollectionConfig(
                    **{
                        **config,
                        "columns": tuple(config["columns"]),
                        "order_by": tuple(config["order_by"]),
                    }
                )
            )
            bindings[key] = SourceCollectionBinding(
                kind,
                item["name"],
                "text/csv",
                partial(_fetch_postgres, adapter),
                {"transport": "postgresql"},
            )
        elif kind in {SourceKind.WEB, SourceKind.ENTERPRISE_SYSTEM}:
            bindings[key] = _http_binding(kind, item["name"], item[driver], collector)
        else:
            raise ValueError
    return bindings


def _http_binding(
    kind: SourceKind, name: str, options: object, collector: HttpDocumentCollector
) -> SourceCollectionBinding:
    if not isinstance(options, dict):
        raise TypeError
    options = dict(options)
    is_paginated = "pagination" in options
    pagination = options.pop("pagination", None)
    config = HttpCollectionConfig(**options)
    if is_paginated:
        if (
            kind != SourceKind.ENTERPRISE_SYSTEM
            or config.content_type != "text/csv"
            or config.enable_conditional_get
            or not isinstance(pagination, dict)
        ):
            raise ValueError
        return SourceCollectionBinding(
            kind,
            name,
            CSV_PAGE_BUNDLE_TYPE,
            partial(
                _fetch_paginated_csv, config, HttpCsvPaginationConfig(**pagination)
            ),
            {"transport": "http", "pagination": "snapshot_cursor"},
        )
    conditional = None
    if config.enable_conditional_get:
        binding_identity = json.dumps(
            {"http": asdict(config), "name": name, "kind": kind.value},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        conditional = ConditionalSourceReader(
            hashlib.sha256(binding_identity).hexdigest(),
            partial(collector.fetch_conditional, config),
        )
    return SourceCollectionBinding(
        kind,
        name,
        config.content_type,
        partial(collector.fetch, config),
        {"transport": "http"},
        conditional,
    )


async def _fetch_paginated_csv(
    config: HttpCollectionConfig, pagination: HttpCsvPaginationConfig
) -> bytes:
    """Preserve each response in one atomic original after all pages arrive."""
    pages = await fetch_csv_pages(config, pagination)
    try:
        return await run_in_threadpool(build_csv_page_bundle, pages)
    except ValueError:
        raise HttpCollectionError("source_pagination_bundle_limit") from None


def _valid_text(value, maximum):
    return (
        isinstance(value, str)
        and 1 <= len(value) <= maximum
        and all(ord(char) >= 32 and ord(char) != 127 for char in value)
        and bool(value.strip())
    )


async def _fetch_postgres(adapter: PostgresCollectionAdapter) -> bytes:
    snapshot = await run_in_threadpool(adapter.capture)
    return snapshot.content
