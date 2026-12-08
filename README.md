# OtterWorks

A collaborative file storage and document editing platform — functionally equivalent to Google Drive + Google Docs. Built as a polyglot microservices system to demonstrate a realistic enterprise technology stack.

## Prerequisites

- [Docker](https://docs.docker.com/get-docker/) and [Docker Compose](https://docs.docker.com/compose/) v2+
- ~12 GB of available RAM (for running all infrastructure and services locally)
- GNU Make (optional, for shorthand commands)
- Runs on both x86_64 and Apple Silicon (ARM64) — no Rosetta required

Individual service development may also require the language toolchains listed in the [Services](#services) table below.

## Quick Start (Local Development)

```bash
# Start infrastructure (Postgres, Redis, LocalStack, MeiliSearch, observability stack)
make infra-up

# Start all application services (builds images on first run)
make up

# Open the app
open http://localhost:3000        # Web App (React / Next.js)
open http://localhost:4200        # Admin Dashboard (Angular)
```

Or without Make:

```bash
docker compose -f docker-compose.infra.yml up -d
docker compose -f docker-compose.infra.yml -f docker-compose.yml up -d --build
```

On first run, `scripts/init-db.sql` creates the required Postgres databases and `scripts/localstack-init.sh` provisions S3 buckets, SQS queues, SNS topics, and DynamoDB tables in LocalStack automatically.

To stop everything:

```bash
make down
```

## Services

| Service | Language | Framework | Port | Description |
|---------|----------|-----------|------|-------------|
| API Gateway | Go 1.22 | Chi | 8080 | Request routing, rate limiting, JWT validation |
| Auth Service | Java 17 | Spring Boot 3 | 8081 | Authentication, authorization, user management |
| File Service | Rust (stable, 1.91.1+) | Actix-Web 4 | 8082 | File upload/download, S3 integration, versioning |
| Document Service | Python 3.12 | FastAPI | 8083 | Document CRUD, version history, snapshots |
| Collaboration Service | Node.js 20 | Socket.io | 8084 (HTTP) / 8085 (WS) | Real-time collaborative editing (CRDT via Yjs) |
| Notification Service | Kotlin 1.9 | Ktor 2.3 | 8086 | Event-driven notifications (email, in-app, webhook) |
| Search Service | Python 3.12 | Flask 3.0 | 8087 | Full-text search via MeiliSearch |
| Analytics Service | Scala 3.4 | Akka HTTP | 8088 | Usage analytics, data aggregation |
| Admin Service | Ruby 3.3 | Rails 7.1 | 8089 | Admin dashboard backend |
| Audit Service | C# 12 | ASP.NET 8 | 8090 | Immutable audit trail, compliance |
| Report Service *(legacy)* | Java 8 | Spring Boot 2.5 | 8091 | PDF/CSV/Excel report generation (tech-debt: upgrade target Java 17+, Spring Boot 3.2+) |

> **Note:** The Report Service intentionally uses outdated dependencies (Java 8, Spring Boot 2.5, JUnit 4, javax.\*) and is a candidate for a framework-upgrade exercise. See `services/report-service/pom.xml` for details.

## Frontend Applications

| App | Framework | Port | Description |
|-----|-----------|------|-------------|
| Web App | React 18 / Vite SPA | 3000 | Main user-facing application (served by nginx in production) |
| Admin Dashboard | Angular 17 | 4200 | Administrative interface |
| Mobile (Android/iOS) | Capacitor | — | Native shells wrapping the Web App SPA; see [`frontend/client-app`](frontend/client-app/) |

## Architecture

See [ARCHITECTURE.md](ARCHITECTURE.md) for the full system design, data flow, and infrastructure details.

## Infrastructure

### AWS Resources (App-Specific)
Managed via Terraform in `infrastructure/terraform/`:
- S3 (file storage, data lake, static assets)
- RDS PostgreSQL
- ElastiCache Redis
- DynamoDB (file metadata, audit events, notifications)
- SQS/SNS (event bus)
- MeiliSearch (full-text search)
- Cognito (identity federation)
- CloudFront (CDN)
- ECR (container image repositories)

### Kubernetes
- Helm charts per service in `infrastructure/helm/`
- Base namespace resources (ResourceQuota, LimitRange) in `infrastructure/k8s/`
- Deploys to EKS cluster managed by [platform-engineering-shared-services](https://github.com/Cognition-Partner-Workshops/platform-engineering-shared-services)

### Deploy to AWS

```bash
# Initialize and apply Terraform
make tf-init
make tf-apply          # uses environments/dev.tfvars

# Deploy services to EKS
make deploy-dev
```

### Tear Down

```bash
make teardown-dev
```

## Observability

All observability services run locally via `docker-compose.infra.yml`.

| Tool | URL | Purpose |
|------|-----|---------|
| Grafana | http://localhost:3001 | Dashboards and metrics visualization (admin / otterworks) |
| Prometheus | http://localhost:9090 | Metrics collection and alerting rules |
| Jaeger | http://localhost:16686 | Distributed tracing UI |
| MeiliSearch | http://localhost:7700 | Search engine dashboard |

- **Logging**: Structured JSON logs → Fluent Bit → CloudWatch (production) / stdout (local)
- **Metrics**: Prometheus scraping `/metrics` endpoints + Grafana dashboards in `observability/grafana/dashboards/`
- **Tracing**: OpenTelemetry SDK per service → OTel Collector → Jaeger
- **Alerting**: PrometheusRule definitions in `observability/prometheus/` → Alertmanager

## CI/CD

GitHub Actions workflows in `.github/workflows/`:

| Workflow | Trigger | Description |
|----------|---------|-------------|
| `ci.yml` | Push / PR to `main` | Lint, test, and build changed services (change-detection via path filters) |
| `docker-build.yml` | Push to `main` / tags | Build and push Docker images to ECR |
| `security-scan.yml` | Push / PR | SAST, dependency audit, and container scanning |

## Makefile Commands

Run `make help` to list all available commands. Key targets:

| Command | Description |
|---------|-------------|
| `make infra-up` | Start local infrastructure (Postgres, Redis, LocalStack, MeiliSearch, observability) |
| `make up` | Build and start all application services |
| `make down` | Stop all services and infrastructure |
| `make build` | Build all service Docker images |
| `make logs` | Tail logs for all services |
| `make dev-web` | Backend in Docker + client-app web dev server (HMR) on :3000 |
| `make dev-admin` | Backend in Docker + admin dashboard dev server (HMR) on :4200 |
| `make dev-android` | Backend in Docker + build, sync, and run the Android app (Capacitor) |
| `make dev-electron` | Backend in Docker + build and launch the Electron desktop app |
| `make test` | Run tests for all services (does not currently complete; see [Running Tests and Lint](#running-tests-and-lint)) |
| `make lint` | Lint all services (does not currently complete; see [Running Tests and Lint](#running-tests-and-lint)) |
| `make tf-plan` | Plan Terraform changes (dev) |
| `make deploy-dev` | Deploy all services to dev EKS |
| `make teardown-dev` | Tear down the dev environment |

Per-service build targets are also available (e.g., `make build-gateway`, `make build-auth`).

## Project Structure

```
otterworks/
├── services/              # Backend microservices (11 services, 8 languages)
│   ├── api-gateway/       #   Go / Chi
│   ├── auth-service/      #   Java / Spring Boot
│   ├── file-service/      #   Rust / Actix-Web
│   ├── document-service/  #   Python / FastAPI
│   ├── collab-service/    #   Node.js / Socket.io
│   ├── notification-service/ # Kotlin / Ktor
│   ├── search-service/    #   Python / Flask
│   ├── analytics-service/ #   Scala / Akka HTTP
│   ├── admin-service/     #   Ruby / Rails
│   ├── audit-service/     #   C# / ASP.NET
│   └── report-service/    #   Java 8 / Spring Boot 2.5 (legacy)
├── frontend/              # Web app (React/Next.js) + Admin dashboard (Angular)
├── infrastructure/
│   ├── terraform/         #   App-specific AWS resources (S3, RDS, DynamoDB, etc.)
│   ├── helm/              #   Per-service Helm charts
│   └── k8s/               #   Base Kubernetes resources (namespace, quotas, limits)
├── shared/
│   ├── proto/             #   Protobuf / gRPC service definitions
│   ├── openapi/           #   OpenAPI specs per service
│   └── events/            #   Event schema definitions (JSON Schema)
├── observability/
│   ├── grafana/           #   Dashboards and provisioning
│   ├── prometheus/        #   Scrape config, alert rules, recording rules
│   ├── jaeger/            #   Jaeger deployment config
│   ├── otel/              #   OpenTelemetry Collector config
│   └── logging/           #   Fluent Bit config and parsers
├── security/
│   ├── policies/          #   Network policies (default-deny, DNS, namespace egress)
│   └── scanning/          #   Trivy container scanning config
├── etl/
│   ├── airflow/           #   Airflow DAGs, plugins, and tests
│   └── spark/             #   Scala Spark processing jobs
├── scripts/               # Deploy and teardown scripts
└── .github/workflows/     # CI/CD pipelines (ci, docker-build, security-scan)
```

## Contributing

### Getting Started

1. Fork the repository and create a feature branch from `main`.
2. Follow the [Quick Start](#quick-start-local-development) instructions to bring up the local environment.
3. Make your changes in the relevant service or module directory.

### Code Standards

- Each service follows the idiomatic conventions of its language (e.g., `go fmt`, `cargo clippy`, `ruff`, `eslint`).
- Lint and test each service you change before committing (see below).

### Running Tests and Lint

`make test` and `make lint` do not currently run to completion. They need every toolchain from the [Services](#services) table on the host (on a machine without Go, `make test` stops at its first step, the API Gateway, and `make lint` does the same without `golangci-lint`). Even with every toolchain installed, both stop at the Auth Service: its Gradle wrapper jar is not committed, so `./gradlew` fails with `Could not find or load main class org.gradle.wrapper.GradleWrapperMain`. The Notification Service has no `gradlew` at all, so `make test` would fail there too, and both targets still `cd frontend/web-app`, which is now `frontend/client-app`. They also assume each service's dependencies are already installed, and they skip the Report Service and Legacy Portal.

Until those targets are fixed, run the checks for the service you changed from its directory, the way CI does (`.github/workflows/ci.yml`). The Gradle services need Gradle 8.6 and JDK 17 on your `PATH`; use a virtualenv for the Python services.

| Service | Directory | Commands |
|---------|-----------|----------|
| API Gateway | `services/api-gateway` | `go vet ./... && go test -race ./...` (`-race` needs cgo and a C compiler such as `gcc`); `make lint` also runs `golangci-lint run`, which CI does not |
| Auth Service | `services/auth-service` | `gradle check` (tests plus Spotless) |
| File Service | `services/file-service` | `cargo fmt --check && cargo clippy -- -D warnings && cargo test` (current stable Rust with `rustup component add rustfmt clippy`, as in CI; the locked AWS SDK crates need 1.91.1+, and `zstd-sys` needs a C compiler such as `gcc`) |
| Document Service | `services/document-service` | `pip install poetry==1.8.2 && poetry install && poetry run ruff check . && poetry run pytest` |
| Collaboration Service | `services/collab-service` | `npm ci && npm run lint && npm test` |
| Notification Service | `services/notification-service` | `gradle check` |
| Search Service | `services/search-service` | `pip install -r requirements-dev.txt && python -m pytest` (CI does not lint this service) |
| Analytics Service | `services/analytics-service` | `sbt test` (needs sbt and JDK 17; the Postgres integration specs use Testcontainers and are skipped without Docker) |
| Admin Service | `services/admin-service` | `bundle install && bundle exec rails db:create db:schema:load && bundle exec rspec` (Ruby 3.3; `bundle install` builds native gems, so install build tools and the libpq and libyaml headers first, e.g. `build-essential libpq-dev libyaml-dev` as in the Dockerfile) with `RAILS_ENV=test`, `DATABASE_URL` unset (Rails would load the schema into that database instead, dropping its admin tables), and a Postgres reachable via `DATABASE_HOST`/`DATABASE_PORT`/`DATABASE_USER`/`DATABASE_PASSWORD`; `db:create` makes the `admin_service_test` database. CI uses `postgres:15` with user and password `otterworks`; against the Quick Start Postgres set `DATABASE_PASSWORD=otterworks_dev` |
| Audit Service | `services/audit-service` | `dotnet test tests/AuditService.Tests` (.NET 8 SDK; a bare `dotnet test` here picks the web project and runs no tests, and that bare form is what CI runs, so CI does not run these tests today) |
| Web App | `frontend/client-app` | `npm ci && npm run lint && npm test` (Node 20.19+, 22.13+ or 24+, required by Vite and ESLint). For changes to the Electron app, also run `npm run build` here (the smoke test serves `dist/`), then `npm ci && npm test` in `frontend/client-app/desktop` on Node 22.12+ (required by the locked Electron); CI does not run it |
| Report Service | `services/report-service` | `mvn test` (Maven and JDK 8) |
| Legacy Portal | `services/legacy-portal` | `./mvnw test` (JDK 11) |
| Billing Service | `services/billing-service` | `uv sync --locked && uv run ruff check app scripts tests && uv run pytest` (run by `.github/workflows/procs-parity.yml`, not the main CI). That workflow also replays the stored-procedure parity scenarios against this service, so for changes to billing logic run the Legacy Billing loop below too |
| Legacy Billing | repository root | Follow the verification loop in `services/legacy-billing/README.md` (needs Docker, `python3` and `uv`), and run the harness checks CI runs before it: `uv run --with ruff==0.9.10 ruff check procs/harness && uv run --with 'psycopg[binary]==3.2.9' --with pyyaml==6.0.2 --with pytest==8.3.5 pytest procs/harness/tests` The pinned `psycopg-binary` has no Python 3.14 wheel, so if `uv` defaults to 3.14, export `UV_PYTHON=3.12` before both the harness checks and the loop (the `make procs-*` targets also run through `uv`). That guide uses `NS=dev`, the same namespace as its local run; substitute a throwaway namespace such as `NS=check` and leave `BILLING_SVC_URL` unset (if set, `procs-parity` replays against that URL and can reset its billing tables), because `make procs-down` deletes that namespace's Postgres volumes even when the stack is stopped |
| Admin Dashboard | `frontend/admin-dashboard` | `npm ci && npm test` (Node 20.9+ or 22+, as in CI's Node 20; needs a local Chrome for Karma's `ChromeHeadless`; as root or in a container, where Chrome's sandbox will not start, run `npm ci && npx ng test --watch=false --browsers=ChromeHeadlessNoSandbox` instead; the `getToken()` spec in `auth.service.spec.ts` currently fails, and CI ignores this job's test result) |

### Commit Guidelines

- Use clear, descriptive commit messages.
- Keep commits focused — one logical change per commit.

### Pull Requests

1. Push your branch and open a PR against `main`.
2. Ensure CI passes (lint, test, build, security scan).
3. Include a concise description of **what** changed and **why**.
4. Link to any relevant issue or user story.

### Adding a New Service

1. Create a directory under `services/<service-name>/` with a `Dockerfile`.
2. Add the service to `docker-compose.yml` with the shared environment block (`x-common-env`).
3. Create a Helm chart in `infrastructure/helm/<service-name>/`.
4. Add OpenAPI and event schemas to `shared/`.
5. Update this README and `ARCHITECTURE.md`.

## License

Proprietary - OtterWorks Inc.
