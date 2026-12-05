"""Run the API with Uvicorn for local and container deployments."""

import argparse
import os
from collections.abc import Sequence

import uvicorn

from agentic_rag import PROJECT_NAME


def main(argv: Sequence[str] | None = None) -> None:
    """Start the configured API process."""

    parser = argparse.ArgumentParser(description=f"Run the {PROJECT_NAME} API")
    parser.add_argument(
        "--host",
        default=os.getenv("AGENTIC_RAG_HOST", "127.0.0.1"),
        help="Bind address (default: 127.0.0.1 or AGENTIC_RAG_HOST)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.getenv("AGENTIC_RAG_PORT", "8000")),
    )
    args = parser.parse_args(argv)
    uvicorn.run(
        "agentic_rag.api.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
    )


if __name__ == "__main__":
    main()
