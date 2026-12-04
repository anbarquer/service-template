# {{ cookiecutter.project_name }}

{{ cookiecutter.project_short_description }}

An **API-first** FastAPI service: the OpenAPI contract is the source of truth. Routes and
abstract controller classes are generated from `openapi.yaml`; you only implement the
business logic. The app follows a **module-first** architecture (a modular monolith ready
to split into services): each domain lives self-contained in `app/modules/<domain>/`,
isolated from the others.

## Requirements

- Python 3.12+ and [uv](https://docs.astral.sh/uv/)
- [Docker](https://www.docker.com/) with Compose, for PostgreSQL{% if cookiecutter.use_taskiq == 'yes' %} and Redis{% endif %}
{%- if cookiecutter.use_kubernetes == 'yes' %}
- To deploy: `kubectl` and a Kubernetes cluster prepared as in
  [Deployment — Kubernetes](#deployment--kubernetes)
{%- endif %}

## Recommended Claude Code tooling

The project ships Claude Code rules in `.claude/rules/` and a `CLAUDE.md`. These four tools make AI-assisted
work on it cheaper and more accurate. None is required to build, run or test the service.

| Tool | What it does |
|---|---|
| [CodeGraph](https://github.com/colbymchenry/codegraph) | Code RAG: indexes the repository into a local knowledge graph of symbols and call paths, so the assistant fetches the relevant source in one query instead of a grep-and-read loop. |
| [Context7](https://github.com/anthropics/claude-plugins-official) | Up-to-date documentation for the project's dependencies (FastAPI, SQLAlchemy, Taskiq, …), so code is written against the pinned versions, not against the model's memory. |
| [RTK](https://github.com/rtk-ai/rtk) | Cuts token consumption: a CLI proxy that condenses command output (tests, git, docker, linters) before it reaches the model's context. |
| [Ponytail](https://github.com/dietrichgebert/ponytail) | Good practices: steers the assistant towards the smallest complete change, no speculative abstractions, and a short review of what was skipped. Adds review and audit skills. |

### Installation

**CodeGraph** needs Node.js. Install the CLI, wire it into Claude Code (MCP server, permissions and prompt
hook), then build this project's index from the repository root:

```bash
npm install -g @colbymchenry/codegraph
codegraph install --target claude --location global
codegraph init            # creates .codegraph/ (gitignored); `codegraph sync` refreshes it
```

**Context7** and **Ponytail** are Claude Code plugins. Inside a Claude Code session:

```text
/plugin install context7@claude-plugins-official
/plugin marketplace add dietrichgebert/ponytail
/plugin install ponytail@ponytail
```

Restart the session afterwards. Ponytail's levels and commands are listed by `/ponytail-help`.

**RTK** is a single binary. Download it from the [releases page](https://github.com/rtk-ai/rtk/releases)
(or follow the repository's README), put it on your `PATH` (e.g. `~/.local/bin`), then install its Claude
Code hook, which rewrites shell commands to their condensed form:

```bash
rtk init --global
rtk gain                  # token savings so far
```

When a condensed result hides something you need, `rtk bypass <command>` runs the raw command.

## Makefile

The `Makefile` centralises the day-to-day commands; `make help` lists them all. Prefer these
targets over calling `uv` or `docker compose` by hand: they keep developers and CI consistent.

```text
make install                  # uv sync --all-groups + generate code (creates uv.lock on first run)
make format                   # ruff format .
make lint                     # ruff check --fix .
make typecheck                # ty check
make test                     # pytest -m 'not contract' --reuse-db -vvv
make coverage                 # same, with --cov=app --cov-fail-under=80
make test-imports             # lint-imports: domain isolation and per-layer purity
make test-contract            # schemathesis fuzzing in-process over ASGI (config: schemathesis.toml)
make test-contract-e2e        # full schemathesis sweep against the running stack
make test-ci                  # build the `ci` image stage and run the whole gate inside it
make start / make stop        # docker compose up/down (env: environment/local)
make logs <service>           # tail a compose service's logs (e.g. make logs db)
make migrate                  # apply the migration chain{% if cookiecutter.use_multi_tenant == 'yes' %} to every tenant in TENANTS{% endif %}
make migration MESSAGE="..."  # autogenerate a revision from the models
{%- if cookiecutter.use_multi_tenant == 'yes' %}
make verify-tenant-schemas    # check every tenant database is at the head of the chain
{%- endif %}
make generate MODULE=<tag>    # regenerate app/modules/<tag>/generated/* (+ controller stub) from openapi.yaml
make generate-all             # regenerate every domain's generated/
make clean                    # remove build, bytecode, test and tool-cache artifacts
```

Quality gate, in order: `make format` → `make lint` → `make typecheck` → `make coverage`
(≥ 80 %) → `make test-imports` (zero broken contracts) → `make test-contract`. From
`make coverage` on, the stack has to be running (`make start`). While iterating,
`uv run pytest -q --reuse-db -m 'not contract' -k <test>` on the module you touch is enough.

## Getting started

### Option A — full stack with Docker Compose (recommended)

    make install
    make start    # PostgreSQL{% if cookiecutter.use_taskiq == 'yes' %}, Redis, the Taskiq worker{% endif %}, migrations and the API with hot reload
    make stop

`docker/docker-compose.yml` reads credentials from variables (`${DB_USERNAME}`, …) and the
Makefile passes `--env-file environment/local`. Calling Compose directly needs the same flags:

    docker compose -f docker/docker-compose.yml --project-directory . --env-file environment/local up --build

**Generated code is regenerated for you.** Compose mounts `./app` over `/code/app`, so the
host tree hides the `generated/` baked into the image, and a fresh clone has none (it is
gitignored). `make start` depends on `make generate-all`; existing `controller.py` files are
never touched, so running it again is safe.

**Migrations apply themselves** through the `migrate` service, and `app` does not start until
it finishes successfully. A failure shows in `make logs migrate`.

### Option B — only PostgreSQL in Docker, the app on the host

    docker compose -f docker/docker-compose.yml --project-directory . --env-file environment/local up db -d
    make install
    export FASTAPI_ENVIRONMENT_FILE=environment/local
{%- if cookiecutter.use_multi_tenant == 'yes' %}
    uv run python -m scripts.migrate_tenants
{%- else %}
    uv run alembic upgrade head
{%- endif %}
    uv run fastapi dev app/main.py --port 8000

Swagger UI at `http://localhost:8000/docs` (served when `EXPOSE_DOCS=true`, the default in
`environment/local`; `environment/production` turns it off).

## API-first workflow

Development always starts from the contract:

    # 1. Edit openapi.yaml
    # 2. Regenerate every domain's generated layer
    make generate-all

    # Or a single tag:
    make generate MODULE=orders

    # The targets always pass --stubs: a new domain also gets its controller stub, and
    # existing controller.py files are left alone. Overwriting one on purpose:
    uv run python scripts/generate.py openapi.yaml --stubs --force --tag orders

For each tag the generator writes, inside `app/modules/<tag>/` (always overwritten):

    generated/
      __init__.py         — empty; avoids the import cycle with controller.py
      controller_base.py  — ABC with one abstract method per endpoint
      router.py           — FastAPI routes that delegate to the controller

You only edit `app/modules/<tag>/controller.py` (the implementation plus `get_controller`
for DI), and `dependencies.py` only when the domain collaborates with another. If the spec
changes and you regenerate, `ty` reports the abstract methods the controller is missing.
Neither the router nor the ABC is ever edited by hand.

An operation that declares `security` is rejected by the generator: this service has no
authentication gate yet, and a protected-looking route would silently be public.

## Errors — RFC 9457 Problem Details

Every error is `application/problem+json` with `type`, `title`, `status`, `detail` and
`instance`, produced by the global handlers in `app/factory.py`. Validation errors (422) add
an `errors` list. Domain exceptions are mapped to HTTP only there, never in a controller.
{%- if cookiecutter.use_sentry == 'yes' %}

## Error reporting — Sentry

[Sentry](https://docs.sentry.io/platforms/python/) is wired in and **off until `SENTRY_DSN` or
`SENTRY_SPOTLIGHT` is set**: CI and the test suite never report anything. `app/core/sentry.py` initialises the
SDK from the settings, tagging each event with the `ENVIRONMENT` and the release
`<project>@<version>`. It is called by `app/main.py`, so only a running API process reports, not
`create_app()` in the tests.{% if cookiecutter.use_taskiq == 'yes' %} The Taskiq worker initialises it on startup too.{% endif %}

| Setting | Default | Meaning |
|---|---|---|
| `SENTRY_DSN` | empty (off) | The Sentry project's DSN, set by the deployment (`environment/development`, `environment/production` leave it empty) |
| `SENTRY_TRACES_SAMPLE_RATE` | `0.0` | Share of requests traced for performance, `0` to `1`; errors are always sent |
| `SENTRY_SPOTLIGHT` | empty (off) | Stream URL of a local [Spotlight](https://spotlightjs.com/) viewer; set by Docker Compose only |

**Locally, events go to Spotlight**, Sentry's single-container viewer for development: `make start`
runs it as the `spotlight` service at <http://localhost:8969>, and Compose points the `app`{% if cookiecutter.use_taskiq == 'yes' %} and
`worker` services{% else %} service{% endif %} at it. It needs no DSN or Sentry account, and shows the same errors, traces
and logs a Sentry project would receive, every request traced. Self-hosted Sentry is not offered
in Compose: it is a stack of more than twenty services, installed by its own script.

What is reported, with the SDK's integrations enabled automatically:

- **Unhandled exceptions** in a request, which the API answers with a 500 Problem Details. 4xx
  responses (validation errors, `HTTPException` with a client status) are not reported.
- **`ERROR` logs** (with their traceback when logged with `exc_info`), such as `logger.exception(...)`.
{%- if cookiecutter.use_taskiq == 'yes' %}
- **Failed tasks**: Taskiq logs each one at `ERROR`, so they arrive through the logging
  integration. Sentry has no Taskiq-specific integration, so tasks don't show as traced
  transactions.
{%- endif %}

The SDK's default of not sending personal data (`send_default_pii`) is kept: request bodies,
cookies and user IPs stay out of Sentry, in line with the no-PII-in-logs rule.
{%- endif %}

## Database migrations

With the Compose stack they apply on `make start`; `make migrate` applies them without
starting the app. On the host:

    uv run alembic upgrade head                         # apply pending migrations
    make migration MESSAGE="orders: create schema"      # autogenerate a revision, then review it
    uv run alembic downgrade -1                         # revert the last migration
    uv run alembic history                              # history
    uv run alembic current                              # the database's current revision

Every module owns a PostgreSQL schema named after it, so a module's **first revision creates
it** (`op.execute('CREATE SCHEMA IF NOT EXISTS orders')`) and its `downgrade()` drops it:
autogenerate does not create schemas. `public` holds extensions only.
{%- if cookiecutter.use_multi_tenant == 'yes' %}

**`alembic upgrade head` touches a single database, and there is one per tenant.** Applying
the chain to all of them is `make migrate` (or `uv run python -m scripts.migrate_tenants`),
which also creates a tenant's database if it does not exist yet. It is safe to run
concurrently (every container start does): a PostgreSQL advisory lock per database makes the
second run wait and find the chain already at head. `make verify-tenant-schemas`
(`--check-only`) reads each database's `alembic_version` and reports any that fell behind,
without applying anything.

## Multi-tenancy: onboarding a tenant

```text
PostgreSQL instance
├── DB: tenant_a
│   ├── schema: invoices    (one schema per module)
│   ├── schema: customers
│   └── schema: public      (extensions only)
├── DB: tenant_b
│   └── … same schemas …
```

The tenant is resolved from the request's `Host`; a host that matches no tenant gets `421`.
Onboarding is three steps, and **none of them is an API call**: the tenant directory is
deployed configuration, not a table.

1. **Add its entry to `TENANTS`** (JSON, in `environment/local` locally or in the deployed
   environment's configuration). `id`, `codename`, `host` and `db_name` are unique: a
   duplicate makes the application fail at startup instead of serving two tenants mixed up.

        TENANTS=[{"id": 1, "codename": "default", "name": "Default", "host": "localhost:8000", "db_name": "{{ cookiecutter.project_slug }}"},
                 {"id": 2, "codename": "acme", "name": "Acme", "host": "localhost:8001", "db_name": "{{ cookiecutter.project_slug }}_acme"}]

2. **Create and migrate its database:** `make migrate` walks `TENANTS`, creates whichever is
   missing and applies the chain. `make start` already does it.

3. **Check they all converge:** `make verify-tenant-schemas`.

**Local only:** telling tenants apart by port (`localhost:8000`, `localhost:8001`) is a
development convenience, since the `Host` header includes the port. Publish the extra port on
the `app` service in `docker/docker-compose.yml` (`"8001:8000"`): it is the same process,
reachable through two real entries, so neither `curl` nor a browser has to forge a header.
In a deployed environment `host` is the tenant's real domain.

The OpenAPI document declares one `servers` entry per tenant, so Swagger UI shows a "Servers"
dropdown to pick the tenant without switching tabs.

**Without `TENANTS`, local settings fall back to a single default tenant** (`localhost:8000`,
database `DB_NAME`), and every other host gets `421`. Deployed environments refuse to start
without it.
{%- endif %}
{%- if cookiecutter.use_taskiq == 'yes' %}

## Background tasks (Taskiq)

The broker lives in `app/worker.py` (Redis streams, with a Redis result backend). Tasks live
next to the domain that owns them, in `app/modules/<domain>/tasks.py`; the worker discovers
them from the filesystem.

```python
from app.worker import broker


@broker.task(task_name='orders.send_receipt', timeout=60)
async def send_receipt(order_id: str) -> None: ...


await send_receipt.kiq(order_id='...')  # enqueue from a service
```

`make start` runs the `worker` service; on the host it is
`uv run taskiq worker app.worker:broker --fs-discover`. Delivery is at-least-once, so tasks must be
idempotent; `.claude/rules/taskiq-tasks.md` covers naming, timeouts, retries and tenancy.

### Monitoring tasks with taskiq-admin

[taskiq-admin](https://github.com/taskiq-python/taskiq-admin) is Taskiq's web panel, the
counterpart of Celery's Flower (which does not work with Taskiq). It lists every task with its
state (queued, running, success, failure), arguments, labels, result or error, and timings.
It is a **local development tool only**: `make start` runs it as the `taskiq-admin` service,
pinned to a release tag, at <http://localhost:3000/tasks>. Its history is kept in a SQLite file
on the `taskiq_admin_data` volume.

How it is wired:

- `app/worker.py` adds Taskiq's built-in `TaskiqAdminMiddleware` to the broker **only when
  `TASKIQ_ADMIN_URL` is set**. The API reports when it enqueues a task and the worker reports
  when it starts and finishes one, each as a fire-and-forget HTTP call; if the panel is down,
  the task still runs and a warning is logged.
- Docker Compose sets `TASKIQ_ADMIN_URL=http://taskiq-admin:3000` for the `app` and `worker`
  services{% if cookiecutter.use_kubernetes == 'yes' %}, and the `dev` Kubernetes namespace runs the panel too (`kubernetes/dev/monitor`){% endif %}.
  No environment file sets it, so tests, CI and production never report to a panel.
- `TASKIQ_ADMIN_API_TOKEN` (in `environment/local`) is the shared secret: the panel rejects
  reports without it.
- To report from a worker running on the host, export
  `TASKIQ_ADMIN_URL=http://localhost:3000` before starting it.

The panel shows tasks, not worker processes: to see whether a worker is alive, check
`make logs LOG_SERVICE=worker`.
{%- endif %}
{%- if cookiecutter.command_line_interface|lower == 'typer' %}

## CLI commands

`manage.py` is a Typer app; each command group lives in `app/commands/`.

    uv run python manage.py --help
    uv run python manage.py hello say-hello --name you
{%- endif %}

## Tests

Tests run against a real PostgreSQL, so **the stack has to be running** (`make start`). The
suite creates its own disposable database on start (`test_<DB_NAME>`, never the development
one) and drops it at the end. If PostgreSQL is unreachable, the run aborts at once with a
message saying so. Each test runs inside a transaction rolled back at teardown.

    uv run pytest                                     # every test
    uv run pytest --reuse-db                          # reuse the test database (faster when iterating)
    uv run pytest --cov=app                           # with a coverage report
    uv run pytest app/modules/<domain> -k test_name   # one test, one domain
    uv run pytest tests/functional                    # cross-cutting tests (healthcheck, contract drift, ...)

`make test`, `make coverage` and `make test-contract` already pass `--reuse-db`. Reuse checks
itself by comparing the reused database's `alembic_version` with the head of the chain, and
rebuilds it when they differ. **That catches a new revision, not an edited one:** after
changing the body of a revision without changing its id, run once **without** the flag.

## Project layout

```text
openapi.yaml                ← source of truth for the contract
schemathesis.toml           ← contract-fuzzing rules, shared by the gate and the CLI
alembic.ini
scripts/
  __init__.py               ← shared terminal helpers (colours, tables)
  generate.py               ← code generator (module-first)
{%- if cookiecutter.use_multi_tenant == 'yes' %}
  migrate_tenants.py        ← applies the Alembic chain to every tenant (or --check-only)
{%- endif %}
environment/
  local                     ← local settings
  ci                        ← settings for the `ci` image stage
  development, production   ← deployed settings; production has EXPOSE_DOCS=false
migrations/
  env.py                    ← imports each module's model (model registry)
  versions/                 ← revisions
docker/
  app/Dockerfile            ← builder, ci, runtime, development, production, local stages
  docker-compose.yml
{%- if cookiecutter.use_kubernetes == 'yes' %}
kubernetes/                 ← plain manifests per environment (dev, prod), see Deployment
{%- endif %}
app/
  main.py                   ← only `app = create_app()`: what `fastapi run` imports
  factory.py                ← ApplicationFactory: lifespan, RFC 9457 handlers, CORS and gzip, routers
{%- if cookiecutter.use_taskiq == 'yes' %}
  worker.py                 ← Taskiq broker
{%- endif %}
{%- if cookiecutter.command_line_interface|lower == 'typer' %}
  commands/                 ← Typer command groups, wired in manage.py
{%- endif %}
  core/                     ← shared infrastructure, never imports a domain
    config.py               ← Settings (pydantic-settings){% if cookiecutter.use_multi_tenant == 'yes' %}, including TENANTS{% endif %}
{%- if cookiecutter.use_multi_tenant == 'yes' %}
    tenancy.py              ← TenantSettings, resolve_tenant: the gate that routes on `Host`
    context.py              ← current tenant per request (ContextVar), read only by core
{%- endif %}
    database/               ← `__init__.py` stays empty so importing orm.py never drags FastAPI in
      orm.py                ← Base, BaseWithId, SoftDeleteMixin, global soft-delete filter
      session.py            ← engine{% if cookiecutter.use_multi_tenant == 'yes' %} per tenant{% endif %}, get_session, DB errors without row values
    pagination/             ← Page, PageParams (no SQLAlchemy) and paginate_select (for repositories)
    errors.py               ← ProblemDetailResponse + RFC 9457 helper
    clock.py                ← Clock, utc_now, get_clock: pins the request's instant once
    params.py               ← RFC3339DateTime, emitted by the generator for date-time params
    openapi.py              ← post-processes the served document
    logs.py                 ← structured JSON logging
    state.py                ← lifespan state (AppState)
    readiness.py            ← one probe per external service, run by GET /readiness/
{%- if cookiecutter.use_sentry == 'yes' %}
    sentry.py               ← init_sentry: Sentry and/or Spotlight, off unless configured
{%- endif %}
  modules/
    <domain>/
      __init__.py           ← EMPTY (avoids an import cycle)
      generated/            ← AUTO-GENERATED, never edited by hand
      controller.py         ← implementation + get_controller (DI)
      dependencies.py       ← OPTIONAL: composition seam towards other domains
      schemas.py            ← Pydantic DTOs
      exceptions.py         ← domain exceptions
      service.py            ← use cases (no FastAPI, no ORM)
      model.py              ← SQLAlchemy entities, in the module's own schema
      repository.py         ← queries (translates ORM errors into domain exceptions)
      tests/
        unit/               ← service and controller tests
        functional/         ← end-to-end HTTP tests
conftest.py                 ← re-exports the shared fixtures, --reuse-db, PostgreSQL check
tests/
  conftest.py               ← shared fixtures: test-database lifecycle, dependency overrides
  database.py               ← disposable test database provisioning
  factories.py              ← polyfactory base factory, bound to the test's session
  contract_hooks.py         ← schemathesis hooks and format strategies, loaded by schemathesis.toml
  functional/               ← cross-cutting tests (healthcheck, contract drift, schemathesis)
  unit/                     ← structural tests (layering)
```

## Adding a domain

Always spec-first:

1. Add the domain's paths under its tag in `openapi.yaml`, including every 4xx/5xx with
   `application/problem+json`.
2. Generate: `make generate MODULE=orders` writes `app/modules/orders/generated/*` and the
   `controller.py` stub.
3. Create `schemas.py` with the Pydantic DTOs.
4. Implement `controller.py` (the stubs raise `NotImplementedError`; each method has `@override`).
5. Create the rest of the domain: `exceptions.py`, `service.py`, `model.py`, `repository.py`.
   Models inherit from `BaseWithId` (and `SoftDeleteMixin` unless the table is a seeded
   catalog) and set `__table_args__ = {'schema': SCHEMA}` with `SCHEMA = 'orders'`.
6. **Only if the domain collaborates with another:** create `dependencies.py` with the seam's
   provider, and declare the new edge in the `domain-independence` contract's
   `ignore_imports` in `pyproject.toml`.
7. Register the model in `migrations/env.py`: the **only** place, since the test database is
   built by the Alembic chain.
8. Generate the migration (`make migration MESSAGE="orders: create schema and tables"`),
   make it create the schema first, review it, and apply it (`make migrate`).
9. Include the router in `app/factory.py`
   (`from app.modules.orders.generated.router import router as orders_router`).
10. Write the failing tests first in `app/modules/orders/tests/`, implement until green,
    then refactor.

## Conventions

**Style:** set by `ruff` and not negotiated per file: `line-length = 120`, single quotes,
and `ty` with zero diagnostics.

**Pinned dependencies:** `pyproject.toml` pins `dependencies` and `dev` with exact versions
(`==`), never `>=`/`^`: a bump is a deliberate, reviewed change in its own commit.

**Commits: Conventional Commits**, `<type>(<scope>): <subject>`.

- **Type:** `feat`, `fix`, `refactor`, `perf`, `test`, `docs`, `chore`, `build`, `ci`,
  `revert`, or `migration` (schema changes through Alembic).
- **Scope:** the affected domain or layer (`api`, `db`, `openapi`, `deps`, `orders`, …).
- **Subject:** imperative, lowercase, no trailing period, ≤ 50 characters.
- **Body:** the why, not the what. Call out side effects: new env vars, required migrations,
  contract breaks. Footers: `Refs: <ticket-id>`, `Closes #N`, `BREAKING CHANGE:`.
- **Atomic:** one logical change per commit; dependency bumps, formatting and migrations go
  apart from the business logic that prompted them.

Project cases: `openapi.yaml` → `feat(openapi)`/`fix(openapi)`, and the body says which tags
must be regenerated. `generated/` → never edited by hand. Migrations →
`migration(db): <what changes>`, and the body says whether it is reversible and whether it
needs downtime or a backfill.

```text
feat(orders): add cancellation window validation

Orders can only be cancelled within 24h of creation, as the
updated contract for the orders tag now documents.

Refs: BACK-501
```

**Docker stages:** `builder` (installs dependencies and regenerates `generated/`), `ci`
(+ dev dependencies, runs the gate), `runtime` (slim, no environment file) and, on top of it,
three flavours that only differ in the `environment/*` file they bake in: `development`,
`production` and `local` (the last stage, so a bare `docker build .` picks it). The deployed
flavours apply migrations before starting the server. `make test-ci` runs the `ci` image on
the Compose network (`DB_HOST=db`): a standalone `docker run` of it cannot find the database.

**`DB_SSL` sets the SSL mode of every PostgreSQL connection** (the API and migrations). It
accepts empty (the default) or a libpq mode (`disable`, `allow`, `prefer`, `require`,
`verify-ca`, `verify-full`); with `ENVIRONMENT` `development` or `production`, anything other
than `require`, `verify-ca` or `verify-full` stops the app from starting. Empty keeps asyncpg's
`prefer`, which retries without encryption after an SSL failure and hides the real error
behind a "no pg_hba.conf entry … no encryption"; `require` never retries.

{%- if cookiecutter.use_kubernetes == 'yes' %}

## Deployment — Kubernetes

### Dependencies

On your machine:

- **kubectl**, configured with a context for the target cluster:
  [install guide](https://kubernetes.io/docs/tasks/tools/).
- **Docker**, to build the image, and push access to a container registry the cluster can
  pull from.

In the cluster:

- **[metrics-server](https://github.com/kubernetes-sigs/metrics-server)**: the API's
  `HorizontalPodAutoscaler` scales on CPU and does nothing without it. Most managed clusters
  ship it; check with `kubectl top pods -A`.
{%- if cookiecutter.use_taskiq == 'yes' %}
- **[KEDA](https://keda.sh/docs/latest/deploy/)** 2.x: the worker's autoscaler is a KEDA
  `ScaledObject` (its `redis-streams` scaler). Without KEDA, applying it fails with
  `no matches for kind "ScaledObject"`.
{%- endif %}

Outside the cluster, reachable from it:

- **PostgreSQL** 18, with the database{% if cookiecutter.use_multi_tenant == 'yes' %} of every tenant in `TENANTS`{% endif %} created and a role
  that can migrate it.
{%- if cookiecutter.use_taskiq == 'yes' %}
- **Redis** 7 or later (the worker's autoscaler reads the stream's consumer-group lag, which
  older versions don't report).
{%- endif %}
{%- if cookiecutter.use_sentry == 'yes' %}
- A **Sentry** project, if errors should be reported: its DSN goes in `config.yml`.
{%- endif %}

### K8s files

```text
kubernetes/
├── dev
│   ├── api
│   │   ├── autoscaler.yml       ← HPA on CPU
│   │   ├── deployment.yml
│   │   └── service.yml
│   ├── config.yml               ← ConfigMap: overrides for environment/development
{%- if cookiecutter.use_taskiq == 'yes' %}
│   ├── monitor                  ← taskiq-admin, development only
│   │   ├── deployment.yml
│   │   └── service.yml
{%- endif %}
│   ├── namespace.yml
│   ├── secret.yml               ← Secret placeholders: DB_PASSWORD{% if cookiecutter.use_taskiq == 'yes' %}, TASKIQ_ADMIN_API_TOKEN{% endif %}
{%- if cookiecutter.use_taskiq == 'yes' %}
│   └── worker
│       ├── autoscaler.yml       ← KEDA ScaledObject on the Redis stream's lag
│       └── deployment.yml
{%- endif %}
└── prod
    ├── api
    │   ├── autoscaler.yml
    │   ├── deployment.yml
    │   └── service.yml
    ├── config.yml               ← ConfigMap: overrides for environment/production
    ├── namespace.yml
    ├── secret.yml
{%- if cookiecutter.use_taskiq == 'yes' %}
    └── worker
        ├── autoscaler.yml
        └── deployment.yml
{%- endif %}
```

Each environment folder holds every manifest it needs, duplicated on purpose so one
environment can change without touching the other. The common objects (`namespace.yml`,
`config.yml`, `secret.yml`) sit at the root of each environment and must exist before the
components that read them:

- `api`: the FastAPI service. Its image's command applies pending migrations (under an
  advisory lock, so replicas starting together are safe) and then serves on port 8000.
{%- if cookiecutter.use_multi_tenant == 'yes' %}
  It migrates every tenant listed in `TENANTS`: onboarding a tenant in a cluster means creating
  its database, adding it to `TENANTS` in `config.yml`, applying the ConfigMap and restarting
  the API (`kubectl -n <env> rollout restart deployment/{{ cookiecutter.project_slug|replace('_', '-') }}-api-deployment`).
{%- endif %}
{%- if cookiecutter.use_taskiq == 'yes' %}
- `worker`: the Taskiq worker, from the same image with `taskiq worker` as its command.
- `monitor` (dev only): the taskiq-admin panel; the dev API and worker report to it.
{%- endif %}

The image already contains its environment file (`environment/development` or
`environment/production`), and environment variables win over it: `config.yml` only carries
what differs per cluster (database host{% if cookiecutter.use_multi_tenant == 'yes' %}, tenants{% endif %}{% if cookiecutter.use_taskiq == 'yes' %}, Redis{% endif %}{% if cookiecutter.use_sentry == 'yes' %}, Sentry{% endif %}). PostgreSQL{% if cookiecutter.use_taskiq == 'yes' %} and
Redis are{% else %} is{% endif %} not deployed here: point the ConfigMap at managed instances.
Exposing the API (Ingress, Gateway, load balancer) is cluster-specific and left to the
cluster's own setup; the Services are `ClusterIP`.

### Build the image

```bash
docker build -f docker/app/Dockerfile --target development -t <registry>/{{ cookiecutter.project_slug|replace('_', '-') }}:dev .
docker build -f docker/app/Dockerfile --target production -t <registry>/{{ cookiecutter.project_slug|replace('_', '-') }}:<version> .
```

Push it, then set the `image` of each deployment to it: `dev` pulls the moving `dev` tag
(`imagePullPolicy: Always`), `prod` pins a release version.

### Manual

First, make sure you're in the correct cluster:

```bash
kubectl config current-context
```

**IMPORTANT**: run it before applying any manifest, or you may deploy to the wrong cluster.

Fill the values in `kubernetes/<env>/secret.yml` locally (never commit them), then apply, with
`env=<dev/prod>`:

- Common (first time, and whenever they change):
  - Namespace: `kubectl apply -f kubernetes/<env>/namespace.yml`
  - ConfigMap: `kubectl apply -f kubernetes/<env>/config.yml`
  - Secret: `kubectl apply -f kubernetes/<env>/secret.yml`
- API:
  - Deployment: `kubectl apply -f kubernetes/<env>/api/deployment.yml`
  - Service: `kubectl apply -f kubernetes/<env>/api/service.yml`
  - HPA: `kubectl apply -f kubernetes/<env>/api/autoscaler.yml`
{%- if cookiecutter.use_taskiq == 'yes' %}
- Worker:
  - Deployment: `kubectl apply -f kubernetes/<env>/worker/deployment.yml`
  - KEDA autoscaler: `kubectl apply -f kubernetes/<env>/worker/autoscaler.yml`
- Monitor (dev only):
  - Deployment: `kubectl apply -f kubernetes/dev/monitor/deployment.yml`
  - Service: `kubectl apply -f kubernetes/dev/monitor/service.yml`
{%- endif %}

Or everything at once, once the namespace exists: `kubectl apply -R -f kubernetes/<env>`.
A pod that changes nothing but its ConfigMap or Secret keeps the old values until it restarts:
`kubectl -n <env> rollout restart deployment`.

`PROPOSAL.md` covers what these manifests leave to each cluster: managed databases, secrets,
ingress and TLS, zero-downtime migrations, monitoring and alerting, and known bottlenecks.
{%- endif %}

## Versioning

`uv run bump-my-version bump patch|minor|major` bumps `pyproject.toml` and the contract's
`info.version` in `openapi.yaml` together.
