"""Run approved source schedules without an API server, agent, or local model."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from contextlib import ExitStack
from dataclasses import asdict
from pathlib import Path

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.access import ResourceAccessControl
from agentic_rag.data_platform.access_contracts import AccessRole
from agentic_rag.data_platform.collection_service import SourceCollectionService
from agentic_rag.data_platform.http_collection import HttpCollectionError
from agentic_rag.data_platform.object_storage import ObjectStoreError
from agentic_rag.data_platform.postgres_collection import PostgresCollectionError
from agentic_rag.data_platform.queue import RedisJobQueue
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.persistence.collection_schedules import PostgresCollectionSchedules
from agentic_rag.persistence.postgres import (
    PostgresDatabase,
    PostgresDataPlatformStore,
    PostgresIndexPublisher,
)
from agentic_rag.runtime.collection import load_collections
from agentic_rag.runtime.healthcheck import COLLECTION_HEARTBEAT_PATH
from agentic_rag.runtime.originals import build_original_store, original_s3_from_env

LOGGER = logging.getLogger(__name__)
DEFAULT_SCAN_LIMIT = 8
POLL_SECONDS = 5


class CollectionScheduler:
    """Scan due sources and keep one active capture on this database session."""

    def __init__(
        self,
        schedules: PostgresCollectionSchedules,
        collector: SourceCollectionService,
        heartbeat: Path | None = None,
    ):
        self._schedules = schedules
        self._collector = collector
        self._heartbeat = heartbeat

    async def run_once(self, *, limit: int = DEFAULT_SCAN_LIMIT) -> dict[str, int]:
        """Handle one bounded due batch and persist safe outcomes per source.

        The store holds a session lock while the source is fetched. Database
        errors end the loop so the supervisor can reopen a clean session.
        """
        outcomes = {"succeeded": 0, "failed": 0}
        due = self._schedules.list_due(limit=limit)
        self._touch()
        for tenant_id, source_id in due:
            with self._schedules.claim(tenant_id, source_id) as schedule:
                if schedule is None:
                    continue
                principal = Principal(tenant_id, schedule.actor_id)
                try:
                    _, job_id = await self._collector.collect(principal, source_id)
                except (HttpCollectionError, PostgresCollectionError) as error:
                    code = error.code
                except PermissionError:
                    code = "permission_denied"
                except KeyError:
                    code = "source_not_found"
                except ObjectStoreError:
                    code = "original_store_unavailable"
                except ValueError:
                    code = "intake_rejected"
                else:
                    self._schedules.complete(schedule, job_id=job_id)
                    outcomes["succeeded"] += 1
                    self._touch()
                    continue
                self._schedules.complete(schedule, error=code)
                outcomes["failed"] += 1
                LOGGER.warning(
                    "scheduled source collection deferred", extra={"code": code}
                )
                self._touch()
        return outcomes

    async def run_forever(self) -> None:
        """Run due scans without a worker pool or concurrent provider downloads."""
        while True:
            await self.run_once()
            await asyncio.sleep(POLL_SECONDS)

    def _touch(self) -> None:
        if self._heartbeat is not None:
            self._heartbeat.touch()


def _bindings_from_env():
    path = os.getenv("AGENTIC_RAG_SOURCE_COLLECTION_BINDINGS_FILE")
    if not path:
        raise ValueError("Scheduled collection requires source bindings")
    return load_collections(path)


def _run_collector(database, schedules, store, resources, *, once):
    bindings = _bindings_from_env()
    queue = RedisJobQueue(
        os.environ["AGENTIC_RAG_QUEUE_URL"],
        stream=os.getenv("AGENTIC_RAG_QUEUE_STREAM") or "agentic-rag:processing",
    )
    resources.callback(queue.close)
    config = original_s3_from_env()
    originals = build_original_store(config) if config is not None else None
    if originals is not None:
        resources.callback(originals.close)
    service = DataPlatformService(
        store,
        PostgresIndexPublisher(database),
        queue=queue,
        original_store=originals,
        original_grace_seconds=float(
            os.getenv("AGENTIC_RAG_ORIGINAL_GRACE_SECONDS") or "3600"
        ),
        original_recheck_seconds=float(
            os.getenv("AGENTIC_RAG_ORIGINAL_RECHECK_SECONDS") or "86400"
        ),
    )
    scheduler = CollectionScheduler(
        schedules,
        SourceCollectionService(service, bindings),
        heartbeat=None if once else Path(COLLECTION_HEARTBEAT_PATH),
    )
    if once:
        return asyncio.run(scheduler.run_once())
    asyncio.run(scheduler.run_forever())
    return {}


def _operator_command(command, schedules, store):
    configuration = json.loads(sys.stdin.read(16_384))
    required = {"tenant_id", "source_id"}
    if command == "set":
        required |= {"actor_id", "interval_seconds"}
    if not isinstance(configuration, dict) or set(configuration) != required:
        raise ValueError("Invalid source schedule input")
    tenant_id, source_id = configuration["tenant_id"], configuration["source_id"]
    if command == "set":
        actor_id = configuration["actor_id"]
        principal = Principal(tenant_id, actor_id)
        binding = _bindings_from_env().get((tenant_id, source_id))
        source = store.get_source(tenant_id, source_id)
        ResourceAccessControl(store).require(principal, source, AccessRole.EDITOR)
        if binding is None or binding.kind != source.kind:
            raise ValueError("Scheduled source requires a matching binding")
        schedules.set_schedule(
            tenant_id, source_id, actor_id, configuration["interval_seconds"]
        )
    if command == "pause":
        schedules.pause_schedule(tenant_id, source_id)
    status = schedules.get_schedule(tenant_id, source_id)
    if status is None:
        raise KeyError("Source schedule is not configured")
    return {"schedule": asdict(status)}


def main() -> int:
    """Run the collector or administer one schedule using private JSON input.

    The database role is the operator boundary. Source access is checked as the
    selected actor, and the continuous runner needs no HTTP signing secret.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("run", "once", "set", "pause", "status"))
    args = parser.parse_args()
    report = {"passed": False}
    try:
        with ExitStack() as resources:
            database = PostgresDatabase(os.environ["AGENTIC_RAG_DATABASE_URL"])
            resources.callback(database.close)
            schedules = PostgresCollectionSchedules(database)
            store = PostgresDataPlatformStore(database)
            if args.command in {"run", "once"}:
                details = _run_collector(
                    database, schedules, store, resources, once=args.command == "once"
                )
            else:
                details = _operator_command(args.command, schedules, store)
            report = {"passed": details.get("failed", 0) == 0, **details}
    except KeyboardInterrupt:
        return 0
    except Exception as error:  # noqa: BLE001 - operator output must exclude config
        report["error_type"] = type(error).__name__
    print(json.dumps(report, default=str), flush=True)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    raise SystemExit(main())
