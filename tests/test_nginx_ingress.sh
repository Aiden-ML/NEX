#!/usr/bin/env bash
# Verify the stock TLS proxy against a temporary backend on a separate Docker network.
set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
fixture=$(mktemp -d)
network="nex-ingress-${fixture##*/}"
upstream="${network}-backend"
proxy="${network}-proxy"
image=nginx:1.27-alpine

cleanup() {
  local status=$?
  if (( status != 0 )); then
    docker logs "$proxy" >&2 || true
    docker logs "$upstream" >&2 || true
  fi
  docker rm -f "$proxy" "$upstream" >/dev/null 2>&1 || true
  docker network rm "$network" >/dev/null 2>&1 || true
  rm -- "$fixture/nginx.conf" "$fixture/tls.crt" "$fixture/tls.key" 2>/dev/null || true
  rmdir -- "$fixture"
}
trap cleanup EXIT

cat > "$fixture/nginx.conf" <<'NGINX'
events {}
http {
    server {
        listen 8000;
        location = /health/live { return 200 "fixture health"; }
        location = /health/ready { return 200 "fixture ready"; }
        location = /v1/session {
            if ($http_authorization != "Bearer nex-fixture-client") { return 401; }
            return 200 "fixture session";
        }
        location = /v1/data/documents/text {
            return 202 "$request_method:$arg_receipt";
        }
        location = /metrics {
            if ($http_authorization != "Bearer nex-fixture-scraper") { return 401; }
            return 200 "fixture_metric 1";
        }
        location / { return 200 "fixture upstream default"; }
    }
}
NGINX

openssl req -x509 -newkey rsa:2048 -nodes -days 1 \
  -subj /CN=127.0.0.1 -addext 'subjectAltName=IP:127.0.0.1' \
  -keyout "$fixture/tls.key" -out "$fixture/tls.crt" 2>/dev/null

docker network create "$network" >/dev/null
docker run --detach --name "$upstream" --network "$network" --network-alias backend \
  --mount "type=bind,src=$fixture/nginx.conf,dst=/etc/nginx/nginx.conf,readonly" \
  "$image" >/dev/null
docker run --detach --name "$proxy" --network "$network" --publish 127.0.0.1::443 \
  --mount "type=bind,src=$repo_root/deploy/nginx/nginx.conf,dst=/etc/nginx/nginx.conf,readonly" \
  --mount "type=bind,src=$fixture/tls.crt,dst=/etc/nginx/tls/tls.crt,readonly" \
  --mount "type=bind,src=$fixture/tls.key,dst=/etc/nginx/tls/tls.key,readonly" \
  "$image" >/dev/null

origin="https://$(docker port "$proxy" 443/tcp)"
https=(curl --silent --show-error --max-time 5 --cacert "$fixture/tls.crt")
health=$("${https[@]}" --fail --retry 8 --retry-all-errors --retry-delay 1 \
  --retry-max-time 20 "$origin/health/live")
[[ "$health" == 'fixture health' ]]
[[ "$("${https[@]}" --fail "$origin/health/ready")" == 'fixture ready' ]]
[[ "$("${https[@]}" --output /dev/null --write-out '%{http_code}' "$origin/v1/session")" == 401 ]]
[[ "$("${https[@]}" --fail --header 'Authorization: Bearer nex-fixture-client' \
  "$origin/v1/session")" == 'fixture session' ]]
[[ "$("${https[@]}" --fail --write-out ' %{http_code}' \
  --header 'Content-Type: application/json' --data '{}' \
  "$origin/v1/data/documents/text?receipt=fixture")" == 'POST:fixture 202' ]]

for path in /metrics /metrics/ /docs /redoc /openapi.json /health /v1 /; do
  status=$("${https[@]}" --output /dev/null --write-out '%{http_code}' \
    --header 'Authorization: Bearer nex-fixture-scraper' "$origin$path")
  if [[ "$status" != 404 ]]; then
    printf 'Expected ingress 404 for %s, got %s\n' "$path" "$status" >&2
    exit 1
  fi
done

scraped=$(docker exec "$proxy" wget -T 5 -qO- \
  --header='Authorization: Bearer nex-fixture-scraper' http://backend:8000/metrics)
[[ "$scraped" == 'fixture_metric 1' ]]
printf 'TLS health and API forwarding, private path rejection, and direct metrics passed.\n'
