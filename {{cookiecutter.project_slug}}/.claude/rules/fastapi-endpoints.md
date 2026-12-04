---
paths:
  - "**/controller.py"
  - "**/controllers.py"
  - "**/controller/**/*.py"
  - "**/controllers/**/*.py"
  - "**/router.py"
  - "**/routers.py"
  - "**/routes.py"
  - "**/routers/**/*.py"
  - "**/api/**/*.py"
  - "**/endpoints/**/*.py"
  - "**/schema.py"
  - "**/schemas.py"
  - "**/schemas/**/*.py"
  - "**/dto.py"
  - "**/dtos.py"
  - "**/main.py"
  - "**/app.py"
  - "**/asgi.py"
  - "**/factory.py"
  - "**/lifespan.py"
  - "**/dependencies.py"
  - "**/errors.py"
  - "**/exceptions.py"
  - "**/handlers.py"
---

# Endpoint Design and Best Practices (FastAPI)

The HTTP layer is strict, predictable and built to scale. See also `layering-di.md` for wiring the
composition function that resolves the controller's DI, `runtime-asgi.md` for startup, event loop and
middleware, and `multi-tenant.md` for the tenant gate every router carries.

## 1. Mandatory Pagination for Collections

- **Never a flat array** if the collection can grow over time.
- **Every listing is declared as paginated in the spec**, with its query parameters and an envelope schema
  with metadata (`{items, total, page, size, pages}`).
- **Use a pagination library, not hand-rolled generics:** don't reinvent a `PaginatedResponse[T]` per module.
  Pagination runs in the repository on the `Select`, not on an already materialised list, and maps rows
  directly to the output schema instead of hydrating the full ORM model before serialising.
- **The page schema SHALL be a named subclass**, not a bare generic alias. FastAPI names the OpenAPI
  component from `__name__`, so an alias produces a generated name (`LimitOffsetPage_ItemRead_`) different
  from the one the spec declares, and that is contract drift. This applies to any generic model exposed over
  HTTP, not just pagination.

```python
class OrderPage(Page[OrderListItem]): ...  # yes


OrderPage = Page[OrderListItem]  # no: generated component name
```

- **If the library needs initialising on the app, that step is not decorative:** without it, a named
  subclass can resolve to the bare generic at runtime and the component name drifts again.

## 2. Filtering and Sorting (Query Parameters)

- **The listing signature is set by the contract, not the controller.** Each spec parameter becomes one
  function parameter with the same constraints the spec declares: there is no room to add a filter the contract does not declare. Grouping parameters into an object is what
  happens just *after* the edge, inside the controller. If the signature has grown long, shorten it in the
  OpenAPI spec.
- **The filter object is built in the controller and is not Pydantic.** It is a `dataclass(frozen=True)`
  declared alongside the schemas, and that exception to "every DTO is Pydantic" (`pydantic-schemas.md`) is
  deliberate: a Pydantic model below the edge raises a bare `ValidationError`, which the global handlers do
  not map (they map `RequestValidationError`) — the client would get a 500 with an ERROR log where the contract
  documents a 422. Below the edge there is nothing left to validate, only something to group.
- **The filter object holds what decides *what* is returned and at what granularity.** Free-text search goes
  in; the aggregation key (`group_by`) too, even though it narrows nothing, because it changes the response
  shape and pulling it out forces threading it separately through every layer. Left out: `page`/`size`
  (they pick a window over the already resolved set), sorting (it only decides sequence) and the path
  identifier (it does not bound a set: it decides a 404). Each travels as its own argument down to the
  repository.
- **Values arrive validated: don't re-validate or re-parse them.** Each parameter is typed from the spec — `Literal[...]` for an `enum`, the RFC 3339 alias for `format: date-time` — and emits its
  constraints (`ge`/`le`, `min_length`), so an out-of-contract value is a framework 422 before the method
  runs. An `if value not in (...)` or a `datetime.fromisoformat` in the controller is work already done and
  a second copy of the valid-values list that must be remembered on every update.
- **The shape of the sort parameter depends on how many fields are sortable, and the contract enumerates
  it.** A resource with a single natural axis takes only the direction (`order=asc|desc`); one with several
  sortable fields takes a repeatable parameter of `+field`/`-field` literals, and their arrival order is the
  precedence: the first wins and each subsequent one only breaks its ties. The allowed combinations are in
  the spec's `enum`, and direction is never a separate free parameter: a `sort_by`+`sort_dir` pair forces
  validating two parameters that only make sense together, cannot express chained criteria and lets a field
  nobody can sort by reach the code.
- **Translating the contract literal into the internal vocabulary lives in the controller, as an explicit
  mapping** — a `dict` of literal → criterion, not stripping the prefix at runtime: the set of literals is
  already fixed by the spec's `enum`, and enumerating them is the edge translation that belongs to this
  layer. Below the controller nobody sees a `+`/`-` again.

```python
_ORDER_CRITERIA: dict[OrderLiteral, SortCriterion] = {
    '+status': SortCriterion(field='status', direction='asc'),
    '-status': SortCriterion(field='status', direction='desc'),
}
```

- **The default sort exists in exactly one place, and it is never the controller.** Either the spec declares
  it (`default: asc`, and then the parameter always arrives with a value), or the absence is passed through
  as-is — "no criteria", an empty tuple — and the repository, the layer that builds the `ORDER BY`, resolves
  it. Inventing it at the edge duplicates the default in two layers and takes away the service's ability to
  tell "no order requested" from "the default order requested".
- **A parameter that changes the response shape is declared with both shapes.** If aggregation turns a list
  of rows into a list of periods, the operation returns two page schemas depending on the parameter: both go
  in the contract with their example and the controller declares the return as the union. A single schema
  with optional fields for both shapes documents a response that is never emitted.
- **A range is validated as a range, and the error comes out as 422.** That `<field>_from` is not after
  `<field>_to` is an invariant the spec cannot express: it lives in the filter object's `__post_init__` and
  is signalled with a dedicated exception that the global handlers (§6) render as the same 422 Problem Details
  as any other validation failure; the controller catches nothing. The filter object **does not import `fastapi`** to achieve that (the repository imports it too, and its
  import contract forbids it), and neither the service nor the repository ever see an invalid range.
- **Every allowed filter is declared in the spec.** If it is not in the contract, the backend does not
  implement it. The naming convention (`<field>_from`/`<field>_to`, named after the field it filters) lives
  in `openapi-design.md` §9.
- **Watch for a parameter that shadows an import.** The name is fixed by the contract, so when a parameter is
  called `status`, `fastapi.status` is what gives way: inside that method the constants are used through
  another path or not at all. Renaming the parameter to save the import is contract drift.

## 3. Thin Controllers

Three responsibilities and no more: extract the request data, call the domain service, and return the DTO it
gives back. **Domain exceptions are not caught here:** they propagate to the global handlers (§6), the only
place that turns them into HTTP. **Branching flow is forbidden:** no `if`/`else` making business decisions
from input data.

## 4. Strict HTTP Verbs and Status Codes

The correct codes per REST semantics, declared in the spec first:

| Verb | Code | Condition |
|---|---|---|
| `GET` | `200 OK` | — |
| `POST` | `201 Created` | Creation; returns the created DTO or at least its id |
| `PUT`/`PATCH` | `200 OK` or `204 No Content` | `200` if it returns the modified resource; `204` if there is no body |
| `DELETE` | `204 No Content` | Never `200`, unless you return the deleted object (not recommended) |

**`404` belongs to the path resource, not to a search without results:** it is returned when the resource at
`/resource/{id}` does not exist. A listing whose filters match no row is a `200 OK` with empty `items` and
`total: 0`.

## 5. Immutable Output DTOs

- **The controller never sees an ORM model.** The repository converts rows and entities into Pydantic DTOs
  (`sqlalchemy-orm.md` §5); the service passes them on, and the controller returns the `*Read` DTO it receives.
- **The path operation declares that DTO as its return type**, so serialisation goes through the schema's
  allow-list and nothing private leaves over HTTP.

## 6. Uniform Error Handling (Problem Details, RFC 9457)

- **Single error contract:** `application/problem+json` with `type`, `title`, `status`, `detail` and
  `instance`. Global handlers are registered with `@app.exception_handler(...)` for
  `RequestValidationError`, Starlette's `HTTPException` (the base of FastAPI's, so the framework's 404/405 and
  the gates' 401/421 also come out as Problem Details), domain exceptions and `Exception`.
- **Domain → HTTP translation in one place:** the mapping (`NotFoundError` → 404, `ConflictError` → 409,
  business validation and invalid ranges → 422) lives only in the handlers, never in a controller
  `try/except`.
- **Don't leak internals:** on an unhandled `Exception`, `500` with a generic `detail` and an `instance` for
  tracing; the stack trace goes to the structured log, never to the HTTP body.

## 7. Idempotency, Concurrency and Caching

- **`PUT` and `DELETE` are idempotent by design.** For a retry-prone creation `POST` (payments, orders),
  support `Idempotency-Key` and deduplicate in the service.
- **Optimistic concurrency** on resources editable by several clients: `ETag` on `GET`, `If-Match` required
  on `PUT`/`PATCH`, and `412 Precondition Failed` if the version doesn't match, backed by a `version_id`
  column.
- **Extended codes:** `409` for uniqueness or state violations, `422` for semantic validation, `429` for rate
  limiting.

## 8. Contracts and HTTP Surface Security

- **The spec is the source of truth:** no route, parameter, status code or schema exists in code unless it is
  in the contract first. The flow is edit spec → implement → drift test (`openapi-design.md`).
- **Payload limits and rate limiting** at gateway/middleware level; don't trust the client.
- **Restrictive CORS:** explicit origins in `CORSMiddleware`; `allow_origins=['*']` together with
  `allow_credentials=True` is forbidden.

## 9. Generated documentation must match what the endpoint returns

Each operation SHALL declare in `responses:` every error code it can really return, not just the 2xx: the
interactive docs show a dropdown per status, and whatever is not declared is documented with the framework's
default shape, which is almost never the real one.

Which codes each operation declares, and how shared ones are factored, is set by `openapi-design.md` §6 and
§11. On the code side:

- **Every documented error points to a real model**, not a placeholder: a `$ref` to a schema not actually
  wired to a `response_model`/`responses=` produces documentation that lies, and only a contract drift test
  catches it.
- **Beware the `model` shortcut in `responses={...}`:** FastAPI documents it under the route's default media
  type (`application/json`) and **there is no per-status override**. If you serve errors with another media
  type, you must emit an explicit `content` mapping with the schema inline (`Class.model_json_schema()`);
  going back to `'model': <Class>` silently reintroduces the wrong media type.
- **The default 422 is not the real one if you rewrite validation errors:** a `RequestValidationError`
  handler with its own format turns FastAPI's `HTTPValidationError` into fiction. Declare the 422 against the
  model the handler produces, both in the spec and in `responses=`.
- **Examples on exposed schemas:** `json_schema_extra={'examples': [{...}]}` in the `model_config` of every
  schema that goes out over HTTP — success and error, domain included — so the docs show a realistic payload,
  not just types.

## 10. Async Discipline for Controllers and Their Dependencies

An endpoint's functional correctness says nothing about whether it scales. In an ASGI app, anything that is
not truly async ends up in a pool of **40 threads** shared by the whole application, and when that pool is
exhausted it is not one endpoint that degrades: the whole process stops.

- **Every path operation SHALL be `async def`.** One declared with `def` runs via `run_in_threadpool`
  (`anyio.to_thread.run_sync`) and holds a thread for the duration of the request.
- **But don't turn a function doing blocking I/O into `async def`.** That doesn't fix it: it moves it from the
  threadpool — where it is at least contained — to the event loop, where it blocks every in-flight request.
  The correct order is to replace the blocking client with an async one; if there really is no alternative,
  leave it `def` consciously and document it.
- **Dependencies follow the same rule, and that is where it slips in most.** A sync `Depends()` spends a
  thread per request even if its body is trivial, because the cost is in the thread hop, not the work. Every
  project dependency is `async def` unless explicitly justified.
- **Measuring the pool, raising its limit and finding a loop blocker** are covered in `runtime-asgi.md` §3–4.

## 11. WebSockets

WebSockets are the only part of the HTTP surface that OpenAPI does **not** describe, so the contract rules in
§8 don't cover them automatically. That doesn't exempt them: the message protocol is documented separately
and incoming payloads are validated with a Pydantic model just like a `POST` body. A WebSocket doing
`json.loads` on what arrives is an endpoint without input validation.

- **The tenant and identity gates apply too, but they can't answer with an HTTP status.** A WebSocket gate
  rejects with `WebSocketException` and a policy close code (`1008`) before `accept()`; an `HTTPException`
  raised there never reaches the client as a 421 or 401.
- **Don't hold a database session for the socket's lifetime.** Open a short one per message from the tenant's
  session factory, so a long-lived connection doesn't pin a pooled connection and an open transaction.

- **Use `async for` over the socket's iterators** (`websocket.iter_text()`, `iter_json()`), not
  `while True`: it handles disconnection for you.

```python
await websocket.accept()
async for data in websocket.iter_text():
    await websocket.send_text(f'Message text was: {data}')
```

- **With `while True` disconnection must be caught by hand**, and in current versions `WebSocketDisconnect`
  is raised by send methods too, not just receive methods: if you wrap only the `receive`, the `try` is
  useless. That is the main reason to prefer `async for`.
- **Catch disconnection only to release resources** (close subscriptions, release the session, unregister the
  client), never as ordinary control flow.
- **Apply the remaining rules the same way:** thin handler (§3), no ORM entities (§5), and domain errors
  translated to documented WebSocket close codes, not free text.
