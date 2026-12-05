# Production Compose template

This template runs the backend API, the Redis worker, Nginx TLS termination,
and Prometheus on one private Docker network. PostgreSQL, Redis, Qdrant, and
the embedding service remain external dependencies; the template requires
their real endpoints instead of starting local substitutes.

Before starting, provide these environment values through a protected `.env`
file or the deployment secret manager:

- `AGENTIC_RAG_AUTH_SECRET`
- `AGENTIC_RAG_CORS_ORIGINS`
- `AGENTIC_RAG_DATABASE_URL`
- `AGENTIC_RAG_QUEUE_URL`
- `AGENTIC_RAG_QDRANT_URL`
- `AGENTIC_RAG_EMBEDDING_URL`
- `AGENTIC_RAG_EMBEDDING_MODEL`
- `AGENTIC_RAG_EMBEDDING_DIMENSION`
- `TLS_CERT_DIR`, containing `tls.crt` and `tls.key`
- `PROMETHEUS_TOKEN_FILE`, containing a bearer token signed by the backend secret

If the deployment uses MCP over HTTP or SSE, set `AGENTIC_RAG_MCP_ALLOWED_ORIGINS`
to a comma-separated list of approved origins, such as `https://tools.example.com`.
An origin contains a scheme, host, and optional port. An empty list denies HTTP
and SSE connections, including saved services. Set the list before upgrading an
existing deployment that uses those services, and restart each API instance when
the list changes. Restrict backend network egress and use dedicated MCP hosts.

Validate the rendered configuration before starting:

```powershell
docker compose -f deploy/compose/production.yml config
```

Start only after the rendered configuration, external dependency reachability,
certificate ownership, and backup/restore policy have been reviewed:

```powershell
docker compose -f deploy/compose/production.yml up -d
```

Do not place secrets, certificates, private keys, or environment-specific
hostnames in Git. The backend and worker intentionally share the same image
and durable service endpoints; the worker consumer name must be unique per
replica. The worker overrides the image HTTP healthcheck with a heartbeat file
check because it does not expose the API port; set
`AGENTIC_RAG_WORKER_HEARTBEAT_FILE` when the default path is not suitable.
