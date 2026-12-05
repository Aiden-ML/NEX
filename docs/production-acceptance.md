# Production acceptance report

Date: 2026-11-27

Source candidate: `3c2a179` (`dev`); acceptance evidence is maintained in subsequent documentation commits.

Scope: backend production runtime, data middle platform, evaluation middle
platform, authentication, persistence and container startup. This report does
not treat the unrelated TrustGraph containers in the local Docker project as
PipesHub or FinRobot dependencies.

## Result summary

| Area | Result | Evidence |
| --- | --- | --- |
| Python compilation | PASS | `python -m compileall -q src tests` |
| Backend regression suite | PASS | 41 tests passed inside the final image |
| Production Uvicorn process | PASS | `/health/live`, `/health/ready`, bearer auth, data ingest, document publish and evaluation run |
| Tenant isolation | PASS | A second synthetic tenant listed zero records |
| Restart recovery | PASS | SQLite data source and evaluation dataset recovered after process restart |
| Production image build | PASS | `agentic-rag-backend:validation` built successfully; production configuration now fails closed without a PostgreSQL DSN |
| Container identity | PASS | Container ran as `uid=10001(appuser)` |
| Container health | PASS | `/health/live` = `ok`, `/health/ready` = `ready` |
| Docker native healthcheck | PASS | API container reported `running/healthy`; its probe checks `/health/ready` and fails closed |
| Worker container healthcheck | PASS | Final-image Worker reported `healthy 0` with the heartbeat probe while using real PostgreSQL and Redis |
| Dependency readiness semantics | PASS | Real PostgreSQL + Qdrant returned `/health/ready` `200`; stopping Qdrant returned `503 index is not ready`; restarting Qdrant restored `200` |
| Production docs exposure | PASS | Final image defaults production docs to disabled; explicit `AGENTIC_RAG_DOCS_ENABLED=true` fails configuration validation, and Compose also sets `false` |
| Production Compose template | PASS | `docker compose config --quiet` rendered with synthetic non-secret values and failed closed when required production variables were absent |
| FinRobot pipeline registry | PASS | All seven configured pipeline keys resolved inside the image |
| FinRobot sidecar startup/auth | PASS | Container `/health` ready; anonymous and wrong-token business access `401`; valid capability token `200` |
| FinRobot real market-data provider smoke | PASS | Image-run `YFinanceProvider.fetch(AAPL, QUOTE)` returned `provider=yfinance` with a price |
| FinRobot SEC provider dependency contract | PASS | Current image pins `edgartools==5.31.5`; `DataObjectException` import and valid-identity provider-chain construction passed |
| FinRobot real SEC provider smoke | PASS | Image-run `EdgarToolsProvider` fetched AAPL XBRL facts and the latest 10-K from SEC; facts were non-empty and six report sections were returned |
| FinRobot business pipeline smoke | BLOCKED | The available `test:test` model failed the `historical_data` `query_financial_data` tool contract; no real model/provider credentials or deterministic fixture are configured |
| PipesHub RAG adapter contract | PASS | Default `/api/v1/retrieve` chunk/citation normalization; legacy `/api/v1/search` is explicit-only and covered by tests |
| Real PipesHub endpoint reachability | PASS | Documented `https://test.pipeshub.com` returned `200` on `/health`; `/api/v1/retrieve` exists and returned `401` without authorization |
| Real PipesHub search | BLOCKED | The endpoint is reachable, but no scoped token or two tenant identities are available for an authorized retrieval and isolation test; the local graph-profile compose plan exceeds the current Docker memory budget |
| PostgreSQL shared persistence and two-instance recovery | PASS | Real PostgreSQL 16 container; two backend instances shared sources and evaluation datasets, preserved tenant isolation, and a replacement instance recovered the records |
| PostgreSQL startup readiness race | PASS | Backend started immediately after PostgreSQL; it logged a bounded retry and later returned `/health/ready` `200` without a process restart |
| PostgreSQL concurrent schema migration | PASS | Two backend instances started against a fresh shared PostgreSQL database; both became ready and `schema_migrations` contained exactly `1|1` after advisory-lock initialization |
| Redis Streams queue contract | PASS | Real Redis 7.4 container round-trip produced a stream message, consumed it through a consumer group, and acknowledged it |
| Redis pending-message recovery | PASS | A second consumer reclaimed an unacknowledged message from a crashed-consumer simulation and ACKed the same message ID |
| Worker end-to-end document delivery | PASS | Final image API enqueued a task; a separate Worker consumed it through Redis, PostgreSQL recorded `succeeded|0`, and Qdrant listed the published collection |
| Queue dispatch and retry reliability | PASS | Dispatch failure is persisted as `FAILED`; manual retry dispatches once and Worker failure retry no longer duplicates queue messages |
| Qdrant vector publish/delete adapter | PASS | Real Qdrant 1.13.6 collection became `green`; two tenant-payload points were published and the requested tenant/version slice deleted to zero points |
| Qdrant startup collection initialization | PASS | Final image initialized a real `qdrant/qdrant:v1.13.6` collection through `QdrantIndexPublisher` with bounded startup retry configuration |
| Semantic vector retrieval | BLOCKED | The adapter requires an explicitly configured embedding service and this environment has no production embedding endpoint or retrieval-quality fixture |
| Nginx TLS termination template | PASS | `nginx:1.27-alpine nginx -t` passed with temporary self-signed files and an explicit `backend` upstream mapping |
| Nginx TLS runtime proxy | PASS | Temporary PostgreSQL-backed API and Nginx containers returned HTTP `308`, HTTPS `/health/live` `200`, unauthenticated `/metrics` `401`, and authenticated metrics successfully |
| Production TLS/reverse proxy | NOT_RUN | No deployment ingress URL, managed certificate, or production network target is configured |
| Authenticated Prometheus metrics endpoint | PASS | `/metrics` requires the configured principal and exposes low-cardinality request counters and duration summaries |
| Prometheus external scrape | PASS | Real `prom/prometheus:v2.53.0` reported the backend target `up` with an empty `lastError` and returned `agentic_rag_build_info` through its query API |
| OTLP/metrics backend | NOT_RUN | No external collector endpoint is configured |
| Soak, load and failover tests | NOT_RUN | Production-sized capacity and failure targets are not defined |

## Reproducible checks

The local production smoke used an isolated temporary SQLite database, a
synthetic bearer secret, synthetic tenant identities, and a temporary port. It
verified:

```text
live=ok
ready=ready
unauthorized_status=401
data_document_status=published
evaluation_run_id_present=true
other_tenant_sources=0
recovered_sources=1
recovered_datasets=1
```

The container smoke used the rebuilt image with its writable application data
directory. It verified health, disabled API documentation, anonymous rejection,
an authenticated source creation, non-root execution, and all seven FinRobot
pipeline registry keys. The validation container was stopped after the probe.

The FinRobot sidecar probe ran from the same rebuilt image with a temporary
capability token. `/health` returned ready, an anonymous request and a wrong
token both returned `401`, and the valid token returned `200` for a protected
business endpoint. This proves service startup and local capability-token
enforcement, not a provider-backed financial analysis run.

The same image also ran FinRobot's real `YFinanceProvider` against `AAPL` and
returned a non-empty quote from `provider=yfinance`. This is a live market-data
provider smoke only; the full business pipeline remains BLOCKED until a
production LLM/provider configuration and deterministic acceptance fixture are
provided.

The current image also validates the FinRobot SEC dependency boundary. FinRobot
2.0.0 currently imports `DataObjectException` from `edgar`, while its declared
`edgartools>=5.31.5` range permits newer incompatible releases. The production
image therefore pins `edgartools==5.31.5`; the import succeeds and a valid SEC
identity registers the `yfinance`, `edgar_tools`, and `news_aggregator` provider
chain. This is a dependency/provider-initialization PASS, not proof that a full
SEC-backed business report is production-ready.

The same image then performed real SEC reads through FinRobot's
`EdgarToolsProvider` using the locked dependency and a valid contact identity.
The AAPL XBRL request returned non-empty facts, and the AAPL 10-K request
returned `has_10k=true`, six sections, and 17,633 characters of MD&A text with
no adapter warnings. This proves the real SEC provider boundary and parsing
path, but not the missing LLM-driven business pipeline.

A full DDM pipeline smoke was attempted with FinRobot's `test:test` model and
the live provider chain. It failed after retries at the critical
`historical_data` step with `Tool 'query_financial_data' exceeded max retries
count of 1`, followed by `PipelineStepError`. The test model does not satisfy
the business tool-call contract, so this result is recorded as BLOCKED rather
than as a successful pipeline run. The temporary validation container was
stopped after the failed attempt.

The PipesHub contract check used the checked-out PipesHub source rather than a
mock service. Its source contract identifies `/api/v1/retrieve` as the
stateless developer RAG/Agent endpoint and defines `chunks[].text`,
`chunks[].record`, and `chunks[].citation`; the adapter and test suite now use
that contract by default. This is a source-compatibility PASS only, not a live
PipesHub integration PASS.

The documented PipesHub test endpoint was also probed read-only. Its
`/health` path returned HTTP `200`, while `POST /api/v1/retrieve` returned
HTTP `401` without a token. This proves endpoint reachability and route
presence, not authorized retrieval, tenant filtering, or evidence correctness.
The latest read-only recheck returned the same `200` and `401` statuses; no
credential or tenant data was sent.

The PipesHub compose plan was inspected without starting or changing that
stack. With `graph-neo4j` enabled, the checked-out compose configuration
declares a 10 GiB application limit plus Qdrant, Neo4j, and Mongo limits; the
current Docker daemon reports about 5.8 GiB total memory and already hosts an
unrelated TrustGraph deployment. Starting that stack here would not be a
controlled production validation environment, so the authorized-search gate
remains BLOCKED.

The follow-up preflight read Docker `MemTotal=6215593984` bytes and confirmed
that the local Neo4j slim compose declares a 12 GiB application limit while
Qdrant declares an additional 4 GiB limit. No repository `.env` file exists in
the backend, workspace root, or PipesHub checkout, and the scoped PipesHub,
LLM, embedding, OTLP, and TLS environment variables are unset. No PipesHub
container was started or changed; the existing `deploy-*` TrustGraph
containers remain outside this validation scope.

The PostgreSQL validation used the rebuilt `agentic-rag-backend:validation`
image with `psycopg 3.3.9` and a temporary PostgreSQL 16 service. Two API
containers used the same DSN and both returned `{"status":"ready",
"storage":"ok"}`. Tenant A registered a source and evaluation dataset on
instance A; instance B read both records, while tenant B saw zero records.
The document ingest/process path then reached `published` and a replacement
instance C recovered the source and dataset after instance A was stopped.
This proves shared persistence, application-level tenant filtering, and
single-instance replacement recovery. It does not prove PostgreSQL HA,
backup/restore, migration rollback, or network failover.

The Qdrant validation used a separately named temporary `qdrant/qdrant:v1.13.6`
container. The adapter created collection `agentic_validation`, published two
points with `tenant_id` and `document_version_id` payloads, observed two points
through Qdrant's scroll API, and then deleted the same tenant/version slice;
the follow-up scroll returned zero points. The test used an injected static
two-dimensional embedder to isolate the vector-store contract. Semantic
quality and end-to-end query ranking remain BLOCKED until a real embedding
service and retrieval acceptance set are configured.

The queue validation used a separately named Redis 7.4 container. A temporary
Python runtime imported the checked-out queue adapter, appended a
`ProcessingTask` to a Redis Stream, consumed it through a consumer group, and
acknowledged the returned message ID. The rebuilt application image contains
`redis 6.4.0` and imports `DataPlatformWorker`. This proves the durable queue
contract and image packaging; worker throughput and failover capacity are not
measured here.

The application-side observability check called the authenticated `/metrics`
endpoint through the API test client and verified request counters and duration
series without request IDs or tenant/user values. When Redis and Qdrant are
configured, `/health/ready` also checks those dependencies before returning
ready, and returns `503` instead of a server error when storage or an index is
unavailable. This proves the application metrics and dependency-readiness
boundary, not delivery to an external Prometheus or OTLP collector.

The deployment template `deploy/prometheus/prometheus.yml` was exercised with
`prom/prometheus:v2.53.0` and a read-only bearer-token volume. The Prometheus
target API reported `health=up` and an empty `lastError` for
`backend:8000/metrics`; a PromQL query then returned
`agentic_rag_build_info{version="0.1.0"}`. This is a local external-scrape
PASS with a real Prometheus process. The OTLP collector, remote write, alert
rules, retention policy, and HA storage remain NOT_RUN.

The rebuilt image was run against a temporary PostgreSQL 16 service. Its
readiness endpoint returned `ready`; an unauthenticated `/metrics` request
returned `401`, while a signed bearer request returned `200` and included both
`agentic_rag_build_info` and `agentic_rag_http_requests_total`. The temporary
API and database containers were stopped after the check.

The Redis recovery validation used two consumers in one real Redis 7.4
consumer group. Consumer A received a task and intentionally did not ACK it.
Consumer B reclaimed the pending message with the configured idle policy,
received the same message ID, ACKed it, and observed no remaining reclaimable
messages. This covers worker-crash recovery for stale pending tasks; it does
not measure claim throughput or Redis failover.

The repository now includes `deploy/nginx/nginx.conf` and deployment notes.
The configuration redirects HTTP to HTTPS, enables TLS 1.2/1.3, disables TLS
session tickets, forwards the client/request headers, and uses bounded proxy
timeouts. Nginx syntax was checked in the official `nginx:1.27-alpine` image
with a temporary self-signed certificate and a test DNS mapping. This proves
the template is loadable; certificate ownership, ingress routing and external
TLS behavior remain NOT_RUN.

The same template was then exercised as a running local reverse proxy with a
temporary PostgreSQL-backed API container and a temporary self-signed
certificate. HTTP `/health/live` returned `308` with an HTTPS `Location`, HTTPS
`/health/live` returned `{"status":"ok","service":"agentic-rag"}`, and the
proxied `/metrics` endpoint returned `401` without a token. A signed bearer
request returned the `agentic_rag_http_requests_total` and
`agentic_rag_build_info` series. The temporary database, API, proxy, network,
and certificate files were removed after the check. This is a local runtime
PASS for the proxy boundary; a managed production ingress and certificate
remain NOT_RUN.

The worker end-to-end validation used the final image with temporary
PostgreSQL 16, Redis 7.4, Qdrant 1.18.0, and a deterministic embedding
fixture. The API returned `queued` for a tenant-scoped text document and
emitted a Redis Stream task. A separate Worker container consumed the task
once; Docker reported `healthy 0` from the heartbeat-based Worker probe. The
database query then returned `succeeded|0`, and the Qdrant collection list
contained the configured validation collection. This proves the final-image
API-to-Redis-to-Worker-to-PostgreSQL/Qdrant path with an explicit local
embedding fixture; it does not qualify semantic retrieval quality or external
embedding service availability. Worker throughput and failover are still not
measured. The separate Redis pending-message recovery check above covers
stale-task reclaim.

The final validation image was rebuilt from the current `dev` checkout and
reported digest `sha256:86eff2e940ab763633550eba1c838736c44becdaca8256556535ee824eaadfb0`.
Running the complete test suite inside that image passed all 41 tests. Import
checks confirmed `redis 6.4.0`, `psycopg 3.3.9`, `httpx 0.29.0`,
`DataPlatformWorker`, and `HttpEmbeddingProvider`. A production app probe with
authentication and CORS configured but without `AGENTIC_RAG_DATABASE_URL`
failed closed with `ValueError: production requires
AGENTIC_RAG_DATABASE_URL`; this prevents accidental SQLite startup in the
production image.

The same image's production settings probe defaulted
`AGENTIC_RAG_DOCS_ENABLED` to `false` when the variable was absent. A separate
probe with the variable explicitly enabled failed closed with
`ValueError: production requires AGENTIC_RAG_DOCS_ENABLED=false`; this closes
the direct-image configuration path that could otherwise expose `/docs`.

After the production-docs hardening rebuild, the current image was rechecked
against the real provider boundaries: `YFinanceProvider.fetch(AAPL, QUOTE)`
returned `provider=yfinance` with non-empty data, and `edgartools==5.31.5`
loaded `DataObjectException` and constructed `EdgarToolsProvider` with a
contact identity. This refreshes provider packaging evidence for the current
image; it does not turn the missing LLM-driven business pipeline into a PASS.

The PostgreSQL startup retry validation used the same final image with a real
PostgreSQL 16 container. The backend started immediately after the database
container and logged `PostgreSQL is not ready; retrying connection (1/10)`;
without any restart, `/health/ready` returned HTTP `200` after PostgreSQL began
accepting connections. The retry budget and delay are configurable, bounded,
and limited to initial connection establishment.

The PostgreSQL schema initialization now records version `1` in
`schema_migrations` while holding a PostgreSQL advisory lock. Two backend
containers were started concurrently against a fresh PostgreSQL 16 database;
both returned readiness `200`, and the direct database query returned `1|1`
for migration row count and maximum version. This validates the current
multi-instance initialization boundary; migration rollback and backup/restore
remain outside this local check.

The final image declares a process-aware Docker-native healthcheck. API
containers probe the public `/health/ready` endpoint, while Worker containers
are detected from PID 1 and use the bounded-age heartbeat file. A temporary
PostgreSQL-backed API and Redis-backed Worker reached `running/healthy`; the
Worker remained at `healthy 0` after task consumption and the container still
runs as the non-root `appuser`. The Compose template makes the Worker probe
explicit and allows the heartbeat path to be configured.

The Qdrant startup validation used the final image and a real
`qdrant/qdrant:v1.13.6` container on an isolated network. The
`QdrantIndexPublisher` initialized collection `agentic_retry` successfully with
`startup_retries=10`; transient connection/5xx startup failures are retried,
while non-retryable 4xx configuration errors still fail immediately. This
proves the real collection initialization boundary, not semantic retrieval
quality, which remains BLOCKED without a production embedding endpoint.

The dependency-readiness validation used the final image with temporary
PostgreSQL 16 and Qdrant 1.13.6 services. After both dependencies were
available, `/health/ready` returned `200` and the container was `healthy`.
Stopping Qdrant caused the live backend to return `503 {"detail":"index is
not ready"}`; restarting the same Qdrant container restored HTTP `200` without
restarting the backend. The temporary containers and network were removed
after the check.

## Required inputs for the blocked gates

To continue the external production acceptance, provide a non-production
validation environment with:

1. A scoped PipesHub service token and two tenant/user identities for allowed
   and denied retrieval cases. The documented test base URL is reachable.
2. FinRobot provider/model configuration and a deterministic ticker fixture or
   recorded provider response policy.
3. PostgreSQL migration policy, backup/restore evidence, object-storage
   endpoint, queue endpoint and production vector-index endpoint.
4. TLS ingress URL, certificate ownership, and the OTLP/metrics endpoint.
5. Explicit latency, error-rate, concurrency, retry and recovery thresholds.

Until these inputs exist, the local SQLite and container results prove the
application boundary and single-node recovery only. They do not qualify the
system for a multi-replica production release.
