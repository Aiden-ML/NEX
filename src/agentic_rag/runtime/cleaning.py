"""Optional remote preprocessing configuration, independent of the upstream runtime."""

import os

from agentic_rag.data_platform.remote_cleaning import RemoteCleaningConfig


def cleaning_from_env() -> RemoteCleaningConfig | None:
    """Parse a complete endpoint/token pair; partial deployment settings fail closed."""
    endpoint = os.getenv("AGENTIC_RAG_CLEANING_URL", "")
    token = os.getenv("AGENTIC_RAG_CLEANING_TOKEN", "")
    if not endpoint and not token:
        return None
    if not endpoint or not token:
        raise ValueError(
            "Remote cleaning URL and bearer token must be configured together"
        )
    try:
        timeout = float(os.getenv("AGENTIC_RAG_CLEANING_TIMEOUT_SECONDS", "30"))
    except ValueError:
        raise ValueError(
            "Remote cleaning timeout must be a finite positive number"
        ) from None
    return RemoteCleaningConfig(
        endpoint,
        token,
        expected_engine_version=os.getenv(
            "AGENTIC_RAG_CLEANING_ENGINE_VERSION", "1.6.2"
        ),
        timeout_seconds=timeout,
    )
