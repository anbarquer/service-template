---
paths:
  - "**/openapi*.yaml"
  - "**/openapi*.yml"
  - "**/openapi*.json"
  - "**/*.openapi.yaml"
  - "**/*.openapi.yml"
  - "**/spec/**/*.yaml"
  - "**/spec/**/*.yml"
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
---

# OpenAPI Contract Design — spec-first

In a spec-first flow the contract is written and validated **before** any code exists, and that changes where
errors show up: a badly designed spec does not fail in the type checker or the tests — it produces an
underspecified contract that nobody notices until production.

**The HTTP layer is generated from the spec.** For every tag, `scripts/generate.py` writes
`app/modules/<tag>/generated/`: `router.py` (paths, methods, parameters with their constraints, status codes,
documented responses, `operation_id`, the tenant gate) and `controller_base.py` (one abstract method per
operation). Both are gitignored, rebuilt by `make generate-all` and **never edited by hand**: to change a route,
change the spec and regenerate. What is written by hand is everything the spec cannot express: the controller
that implements the abstract methods, the Pydantic schemas whose names the spec references, and the domain
layers below. After regenerating, the type checker reports any abstract method the controller is missing.

What the generator refuses instead of emitting a route that lies:

- An operation that declares `security`, `x-required-permissions` or `x-scope-aware`: there is no
  authentication gate to attach yet, so it would be published as protected and served as public.
- A tag that mixes `x-skip-tenant: true` operations with gated ones: the tenant gate is router-wide, so the
  flag would be silently ignored. Ungated operations (a load-balancer health check) get a tag of their own.
- A `multipart/form-data` body declared inline instead of as a `$ref` to a component.

## 1. Validate the spec by running tooling, not by reading it

- After editing the spec, run an OpenAPI validator/linter on it: it catches broken refs and structural
  inconsistencies before any business logic is written.
- Don't start implementing until that run is clean. The cycle is edit spec → validate → `make generate` →
  implement the controller and below → drift test (§8), which compares what the application serves against
  the spec.
- Every name the spec fixes (operation ids, component names, parameter names) is a **design decision you make
  when writing the YAML**, not a detail adjusted later. The generator copies route-level names verbatim; the
  schema component names are the ones your Pydantic classes must reproduce exactly.

## 2. Tags are domain boundaries, not visual groupings

- One tag per module, and it is the operation's **first** tag. Don't mix operations from two modules under one
  tag, and don't split a module into two tags for documentation convenience. Tags that only group in the UI go
  after the one defining the boundary.

## 3. `operationId` is part of the contract

- It becomes the method name in every client generated from the spec, and the generated router passes it as
  `operation_id=` so the served document matches: a careless one leaves an ugly name in other people's code.
- It also names the controller method: the generator strips a FastAPI-style `_<path>_<method>` suffix if
  present and uses the rest, so `list_users` becomes `async def list_users(...)` in the abstract controller.
- Choose it by hand and consistently: `snake_case`, verb first (`list_users`, `get_me`, `create_order`).
- The drift test (§8) compares it.

## 4. Consistent paths

- **No trailing slash**, across the whole spec: mixing `/users` and `/users/` produces inconsistent URLs in
  the docs and in any client.
- Kebab-case URLs, plural nouns for collections, path parameters named after their entity
  (`/orders/{order_id}/lines`).
- Order paths for human readability. The constraint of registering static routes before parametric ones
  (`/items/stats` before `/items/{item_id}`) belongs to the router, not the spec.
- **Paths never encode the tenant.** The tenant is resolved from the `Host` (`multi-tenant.md`); a
  `/{tenant}/...` prefix would duplicate it and open a second, unchecked way to pick one.

## 5. One schema family per operation, each with its own name

- Don't reuse the same schema for create, update and read: they are separate families even if they share base
  fields (`pydantic-schemas.md` §4).
- Name by role: `<Entity>Create`, `<Entity>Update`, `<Entity>Read`, `<Entity>ListItem` for reduced
  projections, `<Entity>Page` for the pagination envelope.
- **Every schema the code must replicate needs its own name and explicit fields.** A pagination envelope
  declared as an anonymous generic `$ref` ends up with a component name different from the one the framework
  generates from the class — real contract drift (`fastapi-endpoints.md` §1).

## 6. Declare every real error, share the repeated ones

- Every 4xx/5xx the endpoint can really return goes in `responses:`, with its `content` and a `schema`
  pointing to the project's **shared** error model. Never an ad-hoc error schema per domain.
- Codes repeated across operations (the security scheme's 401, the tenant gate's 421, validation's 422) are
  declared **once** in `components.responses` and referenced with `$ref`. The 422 points to the model the
  validation handler really produces, not the framework's default (`fastapi-endpoints.md` §9).

## 7. Rich types and meaningful descriptions

- Declare constraints in the spec itself: `minimum`/`maximum` on pagination integers, `format: date`/`uri`/
  `email` where applicable, explicit nullability (§12: in 3.1 it is a type union, and the 3.0 flag is
  silently ignored). These are what become model constraints (`pydantic-schemas.md` §2); if the spec doesn't
  declare them, the code won't have them either and the contract is underspecified even though it "works".
- Write `description:` with real business context (why a field is excluded, where a value comes from, which
  claim is read): the spec is living documentation for external consumers.
- **But short, not an essay.** A `description:` is for whoever integrates the endpoint, not whoever reviews
  the design: point to the contract fact the consumer needs (which error code distinguishes which case, what
  happens when the value is missing, how two filters combine), in a sentence or two. The *why* of a design
  decision — why an object instead of a string, why one parameter exists and not another — lives in the
  project's design docs (an ADR, a design doc) or in a code comment next to the implementation, not in the
  YAML that Swagger UI renders. A `description:` you have to re-read twice to find the useful bit is already
  too long.
- Include examples on exposed schemas, so the docs show a realistic payload instead of just types.
- **Every `200` whose schema is `anyOf`/`oneOf` needs an explicit `example`/`examples` on the media type
  object** (`content.application/json.examples`), not only on each schema referenced by the branches: ReDoc
  and Swagger UI don't synthesise a sample from an `anyOf` branch that is an array — they render it as an
  empty `[]` instead of using the referenced `items` `example` (documented bug:
  github.com/Redocly/redoc/issues/2676). Declare the example at media type level, one entry per branch
  (`examples: {branch_name: {summary: …, value: …}}`), so every possible response shape is actually shown.

## 8. How to detect that the spec was written wrong

- A drift test that rebuilds the schema at runtime and compares it against the spec is the only guarantee
  that the hand-written schemas don't diverge from the contract. The generated router keeps paths, methods,
  parameters and operation ids in step on its own, but property names, nullability and component names come
  from the Pydantic models, and a component name you can't replicate in code is caught there, not in
  production.
- The contract version should be automated alongside the package version; if it is, don't edit it by hand
  when adding an endpoint.

## 9. Name each filter after the field it filters

A filter parameter is named after the field it acts on, not after the data type it carries. For a range,
that means `<field>_from`/`<field>_to`:

```text
?created_from=…&created_to=…   # correct: readable without the spec
?date_from=…&date_to=…         # wrong: doesn't say which date
```

A generic `date_from`/`date_to` looks shorter and is a trap for two reasons that only show up later, when the
name is already public contract:

- **An endpoint may need more than one range.** As soon as a listing filters by two different dates — when it
  was created and when it was last reviewed — the generic name can no longer express it: there is only one
  `date_from`. Naming by field is the only scheme that admits the second range without renaming the first.
- **A resource with two timestamps makes the name ambiguous.** If the entity has `created_at` and
  `closed_at`, `date_from` doesn't say which one it filters, and disambiguating later forces a rename that
  breaks clients.

Corollary: the parameter and the response field share a root, so whoever reads the request knows which field
it resolves against without guessing. The same goes for single-value filters (`status`, `type`), not just
ranges. Get it right the first time: a query parameter is public surface, and fixing the name later is a
breaking change, not a refactor.

## 10. A filter over an enumeration accumulates; it is never single-valued

If a field has a fixed set of possible values and a query parameter filters by that field, the parameter
accepts **several values at once**, not just one: a consumer who wants "in progress or pending" shouldn't
have to pick one. It is declared as an array of `enum`, repeatable in the URL (`style: form` +
`explode: true`, OpenAPI 3's default for a query parameter, but declare it explicitly so spec readers don't
need to know the default by heart):

```yaml
- name: status
  in: query
  required: false
  description: >-
    Order status filter, repeatable (`?status=pending&status=paid`).
    An open, additive set: an order matches if its status is any of
    the given values.
  schema:
    type: array
    # `style: form` can't put an empty array on the wire: it would read as
    # "no filter", so an explicit empty list is not part of the contract.
    minItems: 1
    items:
      type: string
      enum:
        - pending
        - paid
        - shipped
        - delivered
        - cancelled
  style: form
  explode: true
```

With that contract, the three ways of calling the endpoint are valid and equivalent under additive semantics
(any of the present values matches):

```text
GET /customers/{customer_id}/orders                              # no filter: doesn't restrict by status
GET /customers/{customer_id}/orders?status=pending               # one value
GET /customers/{customer_id}/orders?status=pending&status=paid   # several values, repeating the key
```

- **`required: false` and `minItems: 1` don't contradict each other.** The whole parameter may be absent (no
  filter); what can't happen is that it is present with zero values, because `style: form` has no way to
  represent an empty array in the URL — it would be indistinguishable from omitting the parameter.
- **`style: form` is key repetition, never comma-separated.** `?status=pending&status=paid`, not
  `?status=pending,paid`. It is OpenAPI 3's default for `array` with `in: query`, and the spec states it
  explicitly on every affected parameter instead of relying on the reader knowing the default.
- **The rule is for a filter, not for every enumeration.** A parameter that selects the endpoint's own *mode*
  — `group_by` (aggregate by hour/day/month/year) or `order` on a single axis (`asc`/`desc`) — stays a
  single-valued `type: string`: aggregating by hour *and* by day in the same response makes no sense. An
  `order` that also picks **which field** to sort by is the other case, with its own accumulable form in §13.
  The question that separates them: *does it make sense for the consumer to ask for several values at once?*
  If yes, it is an accumulable filter (`status`, `type`, `category`). If not, it is a behaviour selector
  and stays a plain enumeration.
- A new filter enumeration follows this pattern from the first draft of the spec; it is not fixed later — it
  is public surface (§9).

## 11. What a gate rejects is documented on every operation that passes through it

§6 asks for every error an operation can really return. The one always forgotten is the one **not raised by
the operation's code** but by a router-level dependency that runs first: nothing in the controller recalls it
exists, the endpoint's tests pass anyway, and the only symptom is an incomplete contract nobody notices until
a client receives a code the spec doesn't mention.

A router-level gate — resolving the request's tenant, verifying the token, requiring a header — **sets the
floor of codes for every operation hanging from that router**, not just those that mention something in their
signature. The three that escape most often:

- **The routing / multi-tenancy rejection** (`421`, when the `Host` resolves to no known tenant): emitted by
  the gate before any database session exists, so it reaches even public operations.
- **The credentials rejection** (`401`): reaches every protected operation, and only those.
- **An upstream dependency of the gate being down** (`503`): e.g. when tokens are validated against an
  external identity provider and its signing keys can't be fetched. It is not "the database is down", and it
  is not a bare `503` — it carries `Retry-After`, so the shared response declares that header too.

Hence the minimum for a protected operation is `401`, `421` and `500` (plus `503` if the identity gate depends
on an upstream), and for a public one `421` and `500`. **And the reverse: don't declare on a public operation the `401` of a gate it doesn't pass through** —
documenting an impossible rejection is the other half of the same mistake.

- **A new gate is a sweep through every operation, in the same commit.** Adding a rejecting dependency is not
  a local router change: it is an error code that appears across the whole spec at once. If the gate goes in
  and the spec isn't swept, every operation is underspecified.
- **It isn't verified by reading the YAML.** The check is crossing each operation against the gates of the
  router it hangs from; the codes arrive via `$ref` (§6), so an operation missing one shows nothing when read.

## 12. In OpenAPI 3.1 nullability is a type union, not a flag

`nullable: true` is OpenAPI 3.0. **3.1 removed it**: its schemas are JSON Schema 2020-12, where "this field
may be null" is said by unioning the `null` type with the real one. In a document declaring
`openapi: 3.1.x`, `nullable` is not a reserved word — it is an unknown key that every validator and client
generator **silently ignores**.

That is the cost: nothing fails. The document stays valid, the generator doesn't complain, and the field is
published as **non-nullable** while the API returns `null`. Whoever generates a client gets a non-optional
type that blows up on the first real response, and finds out in their code, not yours. The correct form, with
the `format` inside the branch that carries it:

```yaml
        date_of_birth:
          anyOf:
            - type: string
              format: date
            - type: "null"
          description: …
```

- **`type: [string, "null"]` is also valid**, and shorter. `anyOf` is preferred because it is what frameworks
  deriving the schema from the model emit (`str | None`), so the hand-written document and the one the
  application serves compare without translation.
- **`required` and nullable are orthogonal, and together they are the norm.** A field in `required` whose type
  allows `null` says "the key is always there, its value may be missing", which is exactly the contract of a
  payload that never omits keys. Don't remove one thinking you are fixing the other.
- **The oversight isn't always the 3.0 flag.** The other case is a field whose model is optional and whose
  schema declared no nullability at all: `grep nullable` won't find it. Only a field-by-field comparison of the
  spec against the document the application emits at runtime finds it, and that is the check here — the drift
  test of §8, with a concrete rule: if the runtime says a field allows `null`, the spec must say so too.
  Comparing only property *names* lets both variants through.

## 13. Sorting is requested per field with a sign, and it accumulates

A listing that can be sorted by more than one field — or that will grow to that — exposes **a single `order`
parameter**: a repeatable array of `+field`/`-field` literals, where the sign is the direction (`+`
ascending, `-` descending) and is **mandatory**; the first value is the primary criterion and each following
one only breaks ties. Same wire mechanism as §10 (`style: form` + `explode: true`, declared explicitly) and
`minItems: 1` for the same reason:

```yaml
- name: order
  in: query
  required: false
  description: >-
    Ordering criteria, repeatable (`?order=%2Bpriority&order=-created`;
    `+` has to travel percent-encoded as `%2B`). The `+`/`-` direction is
    mandatory; the first value is primary and each following one only
    breaks ties. Defaults to `-created`.
  schema:
    type: array
    # At least one value, for the same reason as an accumulable enum filter.
    minItems: 1
    items:
      type: string
      enum:
        - +priority
        - -priority
        - +created
        - -created
  style: form
  explode: true
```

- **One parameter for the field and another for the direction doesn't work.** `sort_by=priority&sort_dir=desc`
  cannot express "priority descending and, within each priority, most recent first", and it also makes the
  nonexistent representable (`sort_dir` alone, without `sort_by`). The signed literal keeps both halves
  together, so each array element is a complete criterion on its own and its position is the precedence.
- **`+` travels percent-encoded (`%2B`), and the description's examples write it that way.** A literal `+` in a
  query string decodes as a space, so `?order=+priority` reaches the server as `' priority'` and the enum
  rejects it with a 422 that looks like a mystery. `-` doesn't have that problem, nor does a client building
  the URL with its platform's encoder — the encoding only bites whoever writes the query by hand.
- **The enum lists both signs of every sortable field, one by one.** That is what turns an unsupported field
  into a 422 from the parameter's `Literal` type instead of a parameter the server silently ignores, and what makes the
  spec say *which fields* can be sorted on without reading the code.
- **The default order is part of the contract:** it is stated in the parameter's description and applies
  when no `order` arrives.
- **The last key is always unique.** Without a unique final key, two requests for consecutive pages can repeat
  or lose rows, and `created` is not unique. The repository appends the primary key after whatever criteria
  arrived; it is an implementation guarantee, not a value the client sends.
- **A single sort axis doesn't use this pattern.** If the endpoint sorts by one thing and only the direction is
  selectable, the parameter stays a single-valued `type: string` (`asc`/`desc`), as the last bullet of §10
  says.
- **If the sortable field is a business vocabulary** (a priority, an order status), the order the contract
  promises is that of the catalog governing it, never the alphabetical order of its codename: that precedence
  lives in a column of the catalog itself, not in a `CASE` written in the query.
- **The literal shares its root with the other parameters for the same field.** If the endpoint already
  filters with `created_from`/`created_to`, the criterion is `+created`, not `+created_at`, even though the
  response field is called `created_at`: whoever reads the query sees one root per field (§9).
- A new listing that supports sorting is born with this shape from the first draft of the spec: it is public
  surface (§9).

This is the contract half of the convention. The other half — where the signed literal is translated into
the internal vocabulary and which layer resolves the default order — lives in `fastapi-endpoints.md` §2.
