# Prometheus metrics scrape

`prometheus.yml` scrapes the backend's authenticated `/metrics` endpoint.
The target assumes that the backend service is named `backend` and listens on
port `8000` on the same container network.

Use the direct service-network target. The default public Nginx ingress returns
404 for the metrics path. Standard HTTP method labels remain unchanged.
Extension methods share the `OTHER` label.

Mount a service-to-service bearer token as a read-only file at:

```text
/etc/prometheus/secrets/metrics.token
```

The token must be created with the same `AGENTIC_RAG_AUTH_SECRET` as the
backend and must contain a valid tenant and user identity. Do not commit the
token or the backend signing secret. Mount the file through a deployment
secret manager or a protected volume.

The scrape configuration only proves delivery of the backend metrics to
Prometheus. Alert rules, retention, remote write, and HA storage require
environment-specific production configuration.
