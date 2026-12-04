---
paths:
  - "**/*.py"
  - "**/alembic/**"
  - "**/migrations/**"
  - "**/alembic.ini"
---

# Multi-tenancy — one database per tenant

The application serves N tenants from the same PostgreSQL server, each with its own database, resolved from the
`Host` of the incoming request. There is no `Tenant` table, no `tenant_id` on every row, and no query ever
crosses from one tenant's database into another's: isolation comes from the database the connection is opened
against, not from a column or a `WHERE` clause. Inside each tenant database, every module owns its own schema
(`database-postgresql.md`).

## 1. The tenant directory is static configuration

- A `TenantSettings` model (`id`, `codename`, `name`, `host`, `db_name`) describes each tenant, and a pure
  function `resolve_tenant_by_host(tenants, host)` looks up an exact `host` match and returns `None` when nothing
  matches — it never raises.
- The tenant list is part of `Settings` (a JSON env var, or a single-tenant default), validated when `Settings`
  is built: duplicate `host` or `db_name` values crash process startup, they do not fail an individual request.

**Onboarding a tenant is a deployment action, not an API call.** No endpoint lists, creates or modifies tenants,
and none should be added: the physical database has to exist on the server and be migrated before it serves
traffic, and that is always done by whoever deploys.

## 2. The gate lives at the router layer, like authentication

- Tenant resolution is a FastAPI dependency — not ASGI middleware — attached to every router's
  `dependencies=[...]`, **before** identity verification: the tenant is resolved before the identity, and both
  before any domain logic.
- An unknown host is rejected with `HTTPException(421 Misdirected Request)`, documented in the OpenAPI contract
  like any other gate rejection — never implicit, never missing from the contract.
- **Credentials belong to one tenant.** The identity dependency checks that the token was issued for the
  resolved tenant, so a valid token for tenant A is rejected on tenant B's host (`async-ops.md` §4).

**A new endpoint needs nothing special and declares nothing about tenancy in its signature.** The tenant
dependency is attached once, where routers are built, so every endpoint inherits it; if a router lacks it, fix
the shared construction, not the endpoint. The only ways to break isolation are building a router that skips that shared
construction, or opening a database session outside the session dependency.

## 3. `TenantContext` is for ambient consumers, not business logic

A `TenantContext` (`id`, `codename`, `db_name`) is bound to a `ContextVar` for the duration of the request, with
the same mechanism as any other per-request context (e.g. a `UserContext`). It exists for structured logging,
auditing, or any other consumer that lives outside FastAPI's dependency graph and therefore cannot receive the
tenant as an explicit parameter.

**No module's service or repository reads the tenant `ContextVar`.** The ambient context is read only from the
core. A service that needs to know something about the tenant receives it as an explicit argument from whoever
builds it, never by reading the context on its own.

## 4. A database session always belongs to a known tenant

- **The ORM base layer knows nothing about FastAPI or tenants.** The declarative base, mixins and shared query
  helpers are what every model and repository depend on, and an import contract keeps that chain from ever
  reaching the HTTP layer. The persistence package's `__init__.py` stays empty so that importing the ORM base
  never drags in the session module.
- **The session dependency knows both.** It declares `tenant: TenantContext = Depends(resolve_tenant)` as its
  own parameter — it never reads only the `ContextVar` — so resolving a session without having resolved a tenant
  is a type error, not a runtime case handled by hand.
- **One engine per tenant database, all created in the `lifespan` at startup** from the static directory (§1),
  keyed by `db_name`, published as lifespan state (never `app.state`, see `runtime-asgi.md` §2) and disposed
  on shutdown. With a static directory, creating them lazily buys nothing and races on concurrent first
  requests.
- **Size pools for the whole fleet:** `tenants × (pool_size + max_overflow) × processes` must stay under the
  server's `max_connections`. Keep per-tenant pools small; when the tenant count grows, put a transaction
  pooler (PgBouncer) in front, and then disable asyncpg's prepared-statement cache, which transaction
  pooling breaks.

**No layer outside the core creates an engine, opens a connection or builds its own connection string.** A
script, background job or migration that needs to touch every tenant's database iterates explicitly over the
configured tenants and reuses the core's connection URL composition, never inventing its own.

## 5. Module schemas, and no FK crosses tenants

- Every tenant database contains the same module schemas and tables, created by the same migrations
  (`database-postgresql.md`).
- **A FK can only point to a table in the same database — that is, the same tenant.** Since each tenant lives in
  its own physical database, this is not a rule to remember: PostgreSQL does not allow a FK across databases.
  What needs watching is what PostgreSQL does not prevent: a manual query, a `text(...)` or a script that opens
  two connections (one per tenant) and combines their results in Python. That is not a cross-tenant FK, but it
  breaks the same invariant — treat it with the same suspicion.

## 6. Good practices so new code is multi-tenant from day one

- **Every new module assumes N databases from its first commit.** No "do it for one tenant and generalise
  later": a new module's Alembic migration is rolled out to every known tenant database by the tenant migration
  runner, never with a bare `alembic upgrade head` that touches one database.
- **No maintenance, seed or backfill script assumes "the" database.** It iterates the configured tenants
  explicitly and treats each database as an independent run — error handling included: tenant 3 failing must not
  leave tenant 4 half done.
- **A test that needs two tenants asks for them explicitly**, never assumes which one is active. The suite runs
  against a single test tenant database for the vast majority of cases; cross-tenant isolation is tested once, in
  a dedicated test, not in every business test.
- **If a fixture needs data from another module**, it gets it through a composed factory, never by opening a
  second connection by hand.
- **Only the core tenancy, context and session modules decide which database to connect to.** If a module thinks
  it needs the `db_name` or the request `Host`, the right question is why the core did not already give it what
  it needs as part of the session it injected.
