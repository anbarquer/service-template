---
paths:
  - "**/main.py"
  - "**/app.py"
  - "**/asgi.py"
  - "**/factory.py"
  - "**/lifespan.py"
  - "**/dependencies.py"
  - "**/middleware.py"
  - "**/middleware/**/*.py"
  - "**/middlewares/**/*.py"
  - "**/core/**/*.py"
  - "**/pyproject.toml"
  - "**/Dockerfile"
---

# ASGI Runtime — Startup, Event Loop and Middleware

Rules for the process that serves the application: what gets installed, how long-lived objects are
created and what may sit in a request's path. Per-endpoint design rules live in `fastapi-endpoints.md`;
test suite rules in `testing.md`.

## 1. Server and event loop

- **`uvloop` and `httptools` are part of the deployment, not an optional optimisation.** Uvicorn ships
  with the asyncio loop and a pure-Python HTTP parser by default; with both packages installed it swaps
  them in by itself, without changing a line of code. There is no reason not to have them.
- **`uvloop` does not install on Windows.** If someone develops on Windows and production is Linux,
  declare the dependency with an environment marker (`uvloop; sys_platform != 'win32'`) instead of
  leaving it out for everyone.

## 2. Long-lived objects: lifespan state, never `app.state`

- **Every object created at startup and used during the request-response cycle** — HTTP client, database
  engine, connection pool, cache client — is created in the `lifespan` and published by yielding it from
  the `yield`. It becomes available on `request.state`.
- **`app.state` is discouraged and must not appear in new code.** Lifespan state is the standard
  mechanism and, unlike `app.state`, it can be typed: declare a `TypedDict` with the state's shape and
  annotate the lifespan as `AsyncIterator[State]`, which lets strict static analysis catch access to a key
  that does not exist.
- **The controller accesses state through an async dependency**, not by reading `request.state` in the
  endpoint body. The dependency is the single place that narrows the state with a `cast` to the
  `TypedDict` (`ty-typing.md` §9) and where the object is replaced in tests.

## 3. The threadpool is a finite, shared resource

- **There are 40 threads for the whole application.** Any synchronous function — path operation,
  dependency or `run_in_threadpool` call — takes one while it runs. Exhausting them does not slow down one
  endpoint: it blocks the whole process. The discipline to avoid it is in `fastapi-endpoints.md` §10.
- **The limit is adjusted in the lifespan**, via
  `anyio.to_thread.current_default_thread_limiter().total_tokens`. Raising it is legitimate when there is
  a blocking library with no async equivalent, but it is the last thing to touch, not the first: there is
  usually an accidental sync dependency behind the exhaustion.
- **If you suspect the pool, measure before touching it.** The limiter exposes `borrowed_tokens`; a
  background task that prints the value when it changes tells you within a minute whether the problem is
  the pool size or who is using it.

## 4. Detecting event loop blocking

- **`PYTHONASYNCIODEBUG=1` warns about any task that takes longer than 100 ms**, with the coroutine's file
  and line. It is the cheapest way to find which endpoint is blocking the loop.
- **It is a development and CI tool, not a production one:** debug mode costs performance, so it is not
  enabled in the deployed image.

## 5. Middleware

- **For custom middleware, pure ASGI; not `BaseHTTPMiddleware`.** The `@app.middleware('http')` decorator
  is sugar over `BaseHTTPMiddleware`, which still carries a performance penalty even though its historical
  bugs are fixed. A pure ASGI middleware is more verbose to write, and that cost is paid once.
- **Middleware runs on EVERY request**, so it cannot contain anything blocking or any synchronous call:
  §3 applies here more strongly than anywhere else.
- **Third-party middleware (CORS, rate limiting, payload limits) is configured, not reimplemented**, under
  the constraints in `fastapi-endpoints.md` §8.
- **Tenant resolution is not middleware**: it is a router-level dependency (`multi-tenant.md` §2).

## 6. Garbage collector: freeze what lives for the whole process at startup

- **At the end of `lifespan` startup, just before `yield`: `gc.collect()`, `gc.freeze()`, and
  `gc.unfreeze` registered on shutdown.** What startup builds — modules, classes, routes, schemas,
  clients — lives as long as the process, and every full collection walks all of it again: a pause of tens
  of milliseconds landing on whichever request triggers it. Once frozen, the collector stops looking at
  it. This improves the tail (p95), not the median.
- **`collect()` goes before `freeze()`** so startup garbage is not frozen, and `freeze()` is the last
  step, to cover everything startup created.
- **`unfreeze()` is registered on lifespan shutdown.** `gc.freeze` does not nest: a single `unfreeze`
  thaws everything. In production there is one lifespan per process, but tests start and stop the
  application several times in the same process, and without it the frozen set accumulates. A test checks
  that `gc.get_freeze_count()` rises while the application serves and returns to its value after
  shutdown.
- **Freezing does not make objects immortal:** reference counting still frees them. Only a cycle among
  frozen objects that becomes garbage stays in memory until the process dies.
- **It does not replace creating fewer objects, and the threshold is not touched without measuring:** a
  higher `gc.set_threshold` delays collection for the whole process, cyclic garbage included.
