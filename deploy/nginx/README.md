# Nginx TLS termination

The template terminates TLS at Nginx. It forwards `/v1/` routes and requests
to `/health/live` and `/health/ready` to the `backend` service on port `8000`.

Mount the certificate and private key as read-only files:

- `/etc/nginx/tls/tls.crt`
- `/etc/nginx/tls/tls.key`

Use a deployment secret manager or a protected volume for the private key.
Do not commit certificates, private keys, or environment-specific hostnames.

The application enforces authentication and resource authorization for the
forwarded API. Nginx handles TLS and sets forwarding headers.

The HTTPS listener returns 404 for other paths, including `/metrics`, `/docs`,
`/redoc`, and `/openapi.json`. Prometheus scrapes the authenticated backend
endpoint directly on the service network. Keep this routing boundary in custom
Nginx configurations.

The backend CI runs `bash tests/test_nginx_ingress.sh` from the repository root.
Run it on Linux with Docker, OpenSSL, and curl. The test loads this configuration
in Nginx with an ephemeral certificate and a synthetic backend. It checks health
and authenticated API forwarding, method and query forwarding, rejection of
other public paths, and direct metrics access on the test network. It publishes
one ephemeral port on loopback.
