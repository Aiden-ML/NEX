"""Caller-bound Agent tools over cloud personal files and reviewed write receipts."""

import json
from dataclasses import asdict
from hashlib import sha256

from starlette.concurrency import run_in_threadpool

from agentic_rag.contracts import Evidence, ToolTrace
from agentic_rag.data_platform.cleaning import StandardTextCleaner
from agentic_rag.data_platform.contracts import RawObject
from agentic_rag.data_platform.parsing import ParseLimits, StandardDocumentParser
from agentic_rag.persistence.personal_space import UPLOAD_BYTES, validate_name


def personal_space_tools(
    operations, principal, chat_id, run_id, permission, evidence_sink
):
    """Bind account, chat and execution permission outside model-controllable arguments.

    These tools use cloud files only. Browser-bound local folders are never
    treated as server filesystem paths. Referenced originals must remain active
    in the caller's catalogue; arbitrary files/other accounts are unavailable.
    """
    space = operations.space

    def factory(trace_sink):
        def report(name, arguments, result, evidence=(), status="success"):
            for item in evidence:
                evidence_sink(item)
            trace_sink(
                ToolTrace(
                    name,
                    arguments,
                    status,
                    evidence_ids=tuple(item.id for item in evidence),
                )
            )
            return {
                "status": status,
                "result": result,
                "evidence": [asdict(item) for item in evidence],
            }

        def failure(name, arguments):
            trace_sink(
                ToolTrace(
                    name,
                    arguments,
                    "error",
                    error="Personal file operation is unavailable, conflicts with a current revision, or is not permitted in this mode",
                )
            )
            return {
                "status": "error",
                "error": "Personal file operation is unavailable, conflicts with a current revision, or is not permitted in this mode",
            }

        async def list_personal_files() -> dict:
            """List your cloud personal files/folders and IDs, excluding trash. Local computer folders are not server files."""
            snapshot = await run_in_threadpool(space.snapshot, principal)
            entries = [
                {
                    key: entry.get(key)
                    for key in ("id", "name", "kind", "parentId", "size", "type")
                }
                for entry in snapshot["entries"]
                if not entry.get("trashed")
            ]
            return report(
                "list_personal_files",
                {},
                {
                    "entries": entries[:200],
                    "revision": snapshot["revision"],
                    "truncated": len(entries) > 200,
                },
                status="partial" if len(entries) > 200 else "success",
            )

        def load(entry_id):
            snapshot = space.snapshot(principal)
            entry = next(
                (
                    entry
                    for entry in snapshot["entries"]
                    if entry["id"] == entry_id
                    and entry["kind"] == "file"
                    and not entry.get("trashed")
                ),
                None,
            )
            if entry is None:
                raise KeyError("File unavailable")
            storage_id = entry.get("storageId") or entry["id"]
            name, mime, body = space.read_file(principal, storage_id)
            parser = StandardDocumentParser(ParseLimits(max_bytes=UPLOAD_BYTES))
            raw = RawObject(
                "",
                principal.tenant_id,
                storage_id,
                name,
                parser.validate_input(body, mime),
                body,
                sha256(body).hexdigest(),
            )
            cleaner = StandardTextCleaner()
            text = "\n\n".join(
                cleaner.clean(section.text).text
                for section in parser.parse(raw).sections
                if section.text.strip()
            )
            current = space.snapshot(principal)
            if not any(item == entry for item in current["entries"]):
                raise PermissionError("Personal file changed while reading")
            evidence = Evidence(
                "personal_" + storage_id,
                name,
                text[:16000],
                metadata={
                    "kind": "personal_file",
                    "entry_id": entry_id,
                    "sha256": sha256(body).hexdigest(),
                    "representation": "parsed_cleaned_text",
                    "truncated": len(text) > 16000,
                },
            )
            return evidence

        async def read_personal_file(entry_id: str) -> dict:
            """Read an active cloud personal file by its listed entry ID, returning an actual citable text snapshot."""
            try:
                evidence = await run_in_threadpool(load, entry_id)
                return report(
                    "read_personal_file",
                    {"entry_id": entry_id},
                    {"truncated": evidence.metadata["truncated"]},
                    (evidence,),
                    "partial" if evidence.metadata["truncated"] else "success",
                )
            except (KeyError, PermissionError, ValueError):
                return failure("read_personal_file", {"entry_id": entry_id})

        async def write_personal_file(
            name: str,
            content: str,
            parent_id: str | None = None,
            replace_entry_id: str | None = None,
        ) -> dict:
            """Save UTF-8 txt/md/csv/json/yaml/yml/log content (at most 64000 characters) to your cloud personal space.

            Omit parent_id for root. Existing files require their explicit
            replace_entry_id. Read-only mode refuses; confirmation mode creates
            a pending request, never a saved file. Only succeeded means written.
            """
            try:
                validate_name(name)
                if len(content) > 64000:
                    raise ValueError("Content too large")
                snapshot = await run_in_threadpool(space.snapshot, principal)
                operation = await operations.submit(
                    principal,
                    chat_id,
                    run_id,
                    "personal_text",
                    {
                        "name": name,
                        "content": content,
                        "parent_id": parent_id,
                        "replace_entry_id": replace_entry_id,
                        "revision": snapshot["revision"],
                    },
                    permission,
                )
                pending = operation["status"] == "pending"
                status = (
                    "approval_required"
                    if pending
                    else "success"
                    if operation["status"] == "succeeded"
                    else "error"
                )
                receipt = {
                    key: operation[key] for key in ("id", "status", "result", "error")
                }
                evidence = (
                    (
                        Evidence(
                            operation["id"],
                            name,
                            json.dumps(receipt, ensure_ascii=False),
                            metadata={"kind": "write_receipt"},
                        ),
                    )
                    if status == "success"
                    else ()
                )
                return report(
                    "write_personal_file",
                    {
                        "name": name,
                        "parent_id": parent_id,
                        "replace_entry_id": replace_entry_id,
                    },
                    receipt,
                    evidence,
                    status,
                )
            except (KeyError, PermissionError, ValueError):
                return failure("write_personal_file", {"name": name})

        async def write_operation_status(operation_id: str) -> dict:
            """Read a citable status receipt, including rejected or unknown outcomes; never execute or retry it."""
            try:
                operation = await run_in_threadpool(
                    operations.get, principal, chat_id, operation_id
                )
                receipt = {
                    key: operation[key]
                    for key in ("id", "kind", "status", "result", "error")
                }
                evidence = (
                    Evidence(
                        operation_id,
                        "操作执行回执",
                        json.dumps(receipt, ensure_ascii=False),
                        metadata={
                            "kind": "write_receipt",
                            "operation_status": operation["status"],
                        },
                    ),
                )
                return report(
                    "write_operation_status",
                    {"operation_id": operation_id},
                    receipt,
                    evidence,
                    "success",
                )
            except (KeyError, PermissionError):
                return failure("write_operation_status", {"operation_id": operation_id})

        return (
            list_personal_files,
            read_personal_file,
            write_personal_file,
            write_operation_status,
        )

    return factory
