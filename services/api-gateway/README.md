# api-gateway

Go (Chi) reverse proxy in front of the OtterWorks backend services. It handles
request IDs, logging, Prometheus metrics (`/metrics`), rate limiting, CORS, JWT
validation, and per-service circuit breakers.

```bash
make test   # go test ./...
```

## Chaos drills (`X-Otter-Chaos`)

The gateway can inject faults into individual requests so you can watch how the
frontend and downstream services cope when the gateway misbehaves.

It is **off by default**. It only runs when `CHAOS_ENABLED=true`, and it is
always off when `ENV=production`, whatever the request header says.

Send the `X-Otter-Chaos` header with one or more comma-separated modes:

| Mode | Effect |
|------|--------|
| `latency=<ms>` | Wait `<ms>` before handling the request (max 10000, to stay inside the 15s read timeout). |
| `error=<status>` | Return `<status>` (400-599) with a JSON body instead of proxying. |
| `drop` | Close the connection without sending a response. |
| `jitter=<pct>` | Fail `<pct>`% of requests at random: `503` by default, or the `error=` status / `drop` if one is also given. |

The middleware runs after JWT validation, so protected routes still need a
valid token (public paths such as `/health` don't). `latency` runs first, so `latency=2000,error=504` waits 2s and then returns
504. Injected responses carry an `X-Otter-Chaos-Injected` header. A header that
can't be parsed is logged and ignored.

Each injected fault is logged at `warn` level (`"component":"chaos"`, with
`chaos_mode`, `request_id` and path) and counted in
`api_gateway_chaos_faults_injected_total{mode,path}`.

### Running a drill locally

```bash
# 1. Start the stack with chaos enabled (from the repo root)
CHAOS_ENABLED=true docker compose -f docker-compose.infra.yml -f docker-compose.yml up -d --build
# or run the gateway on its own
cd services/api-gateway && CHAOS_ENABLED=true JWT_SECRET=dev go run ./cmd/server

# 2. Inject faults
curl -i -H 'X-Otter-Chaos: latency=1500' http://localhost:8080/health
curl -i -H 'X-Otter-Chaos: error=503'    http://localhost:8080/health
curl -i -H 'X-Otter-Chaos: drop'         http://localhost:8080/health   # curl: (52) Empty reply
# /api/v1/* requests made through a frontend proxy (Vite dev server, web/admin
# nginx) reach the gateway, but the proxy turns drop into a 502. /health on
# those frontends is served locally and never reaches the gateway.
for i in $(seq 20); do
  curl -s -o /dev/null -w '%{http_code}\n' -H 'X-Otter-Chaos: jitter=30' http://localhost:8080/health
done

# 3. Check what was injected
curl -s http://localhost:8080/metrics | grep chaos_faults_injected_total
docker compose -f docker-compose.infra.yml -f docker-compose.yml logs api-gateway | grep '"component":"chaos"'
```

To test the web app, add the header to its API requests (for example with a
browser extension that modifies headers). `X-Otter-Chaos` is in the default
CORS allowed headers. If you set `CORS_ALLOWED_HEADERS` yourself, add it there.

To turn chaos off, recreate the container with the new environment:
`CHAOS_ENABLED=false docker compose -f docker-compose.infra.yml -f docker-compose.yml up -d api-gateway`.
A plain `docker compose restart` keeps the old environment.
