---
paths:
  - "**/*.py"
---

# Async Concurrency, Lifecycle and Security

## 1. Async Concurrency Without Blocking the Event Loop

- **Never Block the Loop:** Calling synchronous I/O (`requests`, `time.sleep`, blocking disk reads,
  CPU-bound libraries) inside an `async def` is forbidden. Use async clients (`httpx.AsyncClient`,
  `asyncpg`) or offload blocking work to the threadpool with `run_in_threadpool` (FastAPI's wrapper over
  `anyio.to_thread.run_sync`; `runtime-asgi.md` §3).
- **Sync work whose cost grows with the result size goes to the threadpool at the controller.** For a
  synchronous per-item operation (e.g. signing object-storage URLs with a sync SDK), a collection is
  processed **in the controller** with `run_in_threadpool(helper.process_all, items)` over the items the
  service returned, so the loop never blocks and the service does not carry a cost that grows with the
  page. A single item (a detail view) may be handled inline. An empty collection does not start the
  thread. Cache results the operation can reuse (e.g. a signed URL while most of its TTL remains).
- **Reusable HTTP Client:** a single `httpx.AsyncClient` from the `lifespan` (§2) with explicit timeouts and
  connection limits; never one per request.
- **Always Use Timeouts:** Every external network call has an explicit timeout. An `await` without a
  timeout is an availability leak.
- **Correct Cancellation:** Never swallow `asyncio.CancelledError`; propagate it. Cleanup goes in
  `finally` or in async context managers.

## 2. Application Lifecycle (`lifespan`)

- **Resources in `lifespan`:** the tenant engines, HTTP client and queue connections are created in the
  `lifespan` and closed in its `finally`; how they are published is set by `runtime-asgi.md` §2. Avoid
  mutable module-level global state.
- **Separate Healthchecks:** Expose `liveness` (the process is alive) separately from `readiness`
  (dependencies are ready). Readiness runs a trivial query against **every** tenant database: they share a
  server, but a missing or unreachable database only shows up per database.

## 3. Observability and Logging

- **Structured Logging:** Emit logs as key-value/JSON, never `print`; the tenant and request context are
  added from the ambient context (`multi-tenant.md` §3). The shape of the call is in `python-styleguide.md` §8.
- **No PII or Secrets in Logs:** Never log full bodies with personal data, tokens or credentials.
  Pydantic `SecretStr` helps, but the responsibility lies with whoever logs.
- **Correct Levels:** `ERROR` only for actionable failures; client validation errors (4xx) are
  `INFO`/`WARNING`, not `ERROR` (they must not pollute alerting).

## 4. Secure by Default

- **Validation at the Edges:** validate and sanitise at the HTTP edge (Pydantic schemas) and on calls to
  third parties. The core trusts already-validated types and does not repeat defensive validation.
- **Parameterised Queries:** Always use ORM expressions or bound parameters; building SQL through string
  interpolation is forbidden.
- **Least Exposure:** `Read` schemas are an explicit allow-list (`pydantic-schemas.md` §5).
- **Authentication is a router-level gate, after the tenant gate.** It verifies the credentials and binds the
  identity for the request; a missing or invalid credential is a `401`, a valid identity without the right
  is a `403`. Token signing keys are cached, not fetched per request.
- **A credential is valid for one tenant only.** The identity gate rejects a token whose tenant doesn't match
  the tenant resolved from the `Host` (`multi-tenant.md` §2).
- **Authorisation that limits which rows are visible is a `WHERE` in the query**, never a filter applied after
  fetching: a post-fetch filter breaks pagination totals and leaks through every query that forgets it.
- **Pinned Dependencies:** keep versions pinned and review every bump; never blindly upgrade transitive
  dependencies.
