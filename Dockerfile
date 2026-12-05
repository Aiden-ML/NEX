# Build with this repository as the context: docker build -t nex-rag-backend .
FROM python:3.12-slim
LABEL org.opencontainers.image.title="NEX"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /opt/agentic-rag/backend
COPY pyproject.toml uv.lock README.md LICENSE NOTICE THIRD_PARTY_NOTICES.md ./
COPY docs/licenses ./docs/licenses
COPY src ./src

# Git fetches the pinned public FinRobot source; uv installs the committed lock.
RUN apt-get update \
    && apt-get install --yes --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip install --no-cache-dir uv==0.11.15 \
    && uv sync --locked --no-dev --no-editable \
    && uv pip check

ENV PATH="/opt/agentic-rag/backend/.venv/bin:$PATH"

WORKDIR /opt/agentic-rag/backend
RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /opt/agentic-rag/backend/data \
    && chown -R appuser:appuser /opt/agentic-rag/backend
USER appuser

ENV AGENTIC_RAG_ENV=production \
    AGENTIC_RAG_AUTH_MODE=bearer \
    AGENTIC_RAG_DATABASE_PATH=/opt/agentic-rag/backend/data/agentic_rag.db

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-m", "agentic_rag.runtime.healthcheck"]

CMD ["uvicorn", "agentic_rag.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
