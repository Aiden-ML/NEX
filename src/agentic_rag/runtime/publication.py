"""Deployment-only configuration and credentials for managed PipesHub KBs."""

import json
import os
import re
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path

from agentic_rag.data_platform.pipeshub_publication import (
    PipesHubIndexPublisher,
    PublicationAccount,
)
from agentic_rag.data_platform.store import DataPlatformStore
from agentic_rag.providers.pipeshub_blocks import PipesHubBlocksClient
from agentic_rag.providers.pipeshub_knowledge import PipesHubKnowledgeClient


@dataclass(frozen=True, slots=True)
class PipesHubPublicationConfig:
    """One immutable store label and two origins for the same PipesHub instance."""

    api_url: str
    connector_url: str
    bindings_file: str
    store_id: str


def publication_from_env() -> PipesHubPublicationConfig | None:
    """Read an all-or-nothing publication configuration without exposing values."""
    names = ("API_URL", "CONNECTOR_URL", "BINDINGS_FILE", "STORE_ID")
    values = tuple(
        os.getenv(f"AGENTIC_RAG_PIPESHUB_PUBLICATION_{name}", "") for name in names
    )
    if not any(values):
        return None
    if not all(value.strip() for value in values):
        raise ValueError(
            "PipesHub publication requires API and connector origins, a bindings file and a store id"
        )
    return PipesHubPublicationConfig(*values)


class PublicationAccounts:
    """Read dedicated native owner bindings once from a host-controlled file."""

    def __init__(self, path: str) -> None:
        self._bindings: dict[tuple[str, str], PublicationAccount] = {}
        try:
            with Path(path).open(encoding="utf-8") as source:
                raw = source.read(1_048_577)
            if len(raw) > 1_048_576:
                raise ValueError
            rows = json.loads(raw)
            if not isinstance(rows, list) or not 1 <= len(rows) <= 10_000:
                raise ValueError
            native_ids, tokens = set(), set()
            for row in rows:
                if not isinstance(row, dict) or set(row) != {
                    "tenant_id",
                    "user_id",
                    "upstream_user_id",
                    "token",
                }:
                    raise ValueError
                tenant, user, native, token = (
                    row[key]
                    for key in ("tenant_id", "user_id", "upstream_user_id", "token")
                )
                if any(
                    not isinstance(value, str)
                    or not 1 <= len(value) <= 256
                    or not value.strip()
                    for value in (tenant, user, native)
                ):
                    raise ValueError
                if (
                    not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", native)
                    or not isinstance(token, str)
                    or not re.fullmatch(r"[\x21-\x7e]{1,8192}", token)
                ):
                    raise ValueError
                identity = tenant, user
                if (
                    identity in self._bindings
                    or native in native_ids
                    or token in tokens
                ):
                    raise ValueError
                self._bindings[identity] = PublicationAccount(native, token)
                native_ids.add(native)
                tokens.add(token)
        except (OSError, ValueError, TypeError):
            raise ValueError("Invalid PipesHub publication account bindings") from None

    def get(self, tenant_id: str, user_id: str) -> PublicationAccount | None:
        """Resolve an exact policy owner to its dedicated native account."""
        return self._bindings.get((tenant_id, user_id))


def build_publisher(
    config: PipesHubPublicationConfig,
    store: DataPlatformStore,
    accounts: PublicationAccounts,
    cleanup: ExitStack,
) -> PipesHubIndexPublisher:
    """Build a publisher and register both owned HTTP pools for shutdown."""
    knowledge = PipesHubKnowledgeClient(config.api_url)
    cleanup.callback(knowledge.close)
    blocks = PipesHubBlocksClient(config.connector_url)
    cleanup.callback(blocks.close)
    return PipesHubIndexPublisher(
        store, knowledge, blocks, accounts.get, store_id=config.store_id
    )
