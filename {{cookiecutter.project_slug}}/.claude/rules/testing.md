---
paths:
  - "**/test_*.py"
  - "**/*_test.py"
  - "**/tests/**"
  - "**/conftest.py"
  - "**/factories.py"
  - "**/factories/**/*.py"
  - "**/pytest.ini"
  - "**/pyproject.toml"
---

# Testing — Modular & Async Structure

The suite is the only stability guarantee for a modular architecture: Pytest, 100% async environments, and the
same strict static analysis as production code. The RED → GREEN → REFACTOR cycle and the coverage threshold
are set by the project; this covers structure, fixtures and execution.

## 1. What each level tests

Each level has a single purpose and none replaces another:

- **Domain unit** — pure logic: business rules, calculations, and that the right domain exceptions are raised.
  Touching the database, real network calls or instantiating the web framework is forbidden; dependencies are
  replaced with `unittest.mock.AsyncMock`.
- **Controller unit** — orchestration: that the controller passes the service what it extracted from the
  request and returns the DTO it got back. The service is fully mocked.
- **Error handlers** — that each domain exception maps to its status and Problem Details body. Tested once,
  against the global handlers, never per controller.
- **Endpoint functional** — integration: real HTTP requests against the app with an async client and a
  transactional test database. Validates the full HTTP contract, error format included, and the tenant gate
  (requests carry a `Host` that resolves to the test tenant).

**A module's tests live inside the module**, so they travel with it if it is extracted and per-domain coverage
is measured in isolation; only cross-cutting suites live in the root test tree. **And never mock the layer
under test:** a test that replaces what it claims to test only verifies its own mock.

## 2. Shared fixtures and their scope

- **Centralise the shared ones** (in-memory app, DB engine, HTTP client, dependency overrides, test tenant) in
  the shared suite's `conftest.py`; each module's build on them instead of redefining them.
- **Verify the real reach of `conftest.py` resolution.** Pytest only discovers fixtures in `conftest.py` files
  that are **ancestors** of the test, so if the shared suite lives in a directory that is a sibling of the
  code, its fixtures aren't visible to tests living next to the code: an explicit re-export from a
  `conftest.py` that is an ancestor of all of them is needed. Every new shared fixture means editing both files.
- **Strict typing:** async fixtures declare `AsyncIterator[T]`; sync ones `Iterator[T]` or the returned
  object's direct type.
- **Choose the scope by need, not habit**, knowing what it costs: a `session`-scoped fixture is shared across
  tests and therefore doesn't isolate state; a `function` one isolates but is incompatible with some tools
  (property-based testing frameworks reuse the fixture across generated examples and warn about it). If you
  need both, have two fixtures and document which one is safe for writes.

## 3. Dynamic Data Factories (Polyfactory)

Seeding data with shared global dictionaries or static JSON files is **strictly forbidden**: it makes tests
rigid against any model change. The house tool is **Polyfactory**, and two factory libraries never coexist for
the same models. It derives data from type hints, not field by field, so a new column is covered without
touching the factory.

### Three layers, one question per layer

Mixing them up is what fills test signatures with noise. Bottom to top:

1. **The factory** (factories module) says **how a valid row is built**: bounded fields, resolved FKs, engine
   defaults respected.
2. **The factory fixture** (registered from a `conftest.py`) exposes that class to a test that needs to **vary**
   something — precisely the field the test exercises.
3. **The composed data fixture** (`conftest.py`) returns **already persisted rows** for a test that only needs
   them to exist.

- **The test file doesn't wire factories: it only asks for fixtures.** Declaring the factory, bounding its
  fields, resolving its FKs and binding the session live in the factories module and the `conftest.py`. A
  `SomeFactory.__async_session__ = session` or a `build(...)` with ten kwargs inside the test is configuration
  disguised as a test: it moves the noise to where it gets in the way of reading what is being verified. Only
  fixture names and the values the test actually pins appear in the test.
- **By default, a test asks for data, not factories.** If it needs "a user", "a profile" or "a role" without
  more, the composed fixture delivers it in one name and the test builds nothing. The factory fixture is
  reserved for when the test **pins the value under test** (`create_async(username=…)` to check `username`
  uniqueness). The symptom of doing it the other way round is a signature with three or more factories, which
  also hits the linter's argument limit: when it shows up, what's missing is a composed fixture, not a `# noqa`.
- **Factories are not passed as parameters to the file's own helpers.** Threading `factory=factory` through
  every helper multiplies arguments until it breaks the limit and makes unreadable exactly what you wanted to
  clean up. A test-file helper **uses the imported class directly**: it binds no session and configures
  nothing, so there is nothing to inject. And if the helper only composes rows without taking arguments, it
  stops being a helper and becomes a composed fixture.
- **A composed fixture persists and returns the entity, not a `Callable`.** If it needs parametrising, the
  fixture is parametrised (`params`); it doesn't return a function the test has to call.

### Declaring the factory

- **Two families that don't couple:** `ModelFactory` for Pydantic schemas (input payloads, contract checks) and
  `SQLAlchemyFactory` for ORM entities. They share an API, but even if fields match today they diverge
  tomorrow, and unifying them hides exactly the serialisation bugs functional tests should catch.
- **Every factory inherits from a project base**, never from `SQLAlchemyFactory`/`ModelFactory` directly. The
  bases are declared generic (`SQLAlchemyFactory[T], Generic[T]` with `__is_base_factory__`); if `Generic[T]` is
  omitted, the first parametrised subclass blows up with `TypeError: ... is not a generic class`.
- **Declare only the fields that need constraining:** mirroring the whole model reintroduces the rigidity this
  section forbids.
- **Custom types are resolved in the base, not in each subclass:** extend `get_provider_map()` for Python types
  and `get_sqlalchemy_types()` for unmapped column types. If the data should look localised, configure
  `__faker__` with the project's locale in the base, not field by field.
- **The library's defaults are designed for in-memory objects, not for inserting into a constrained DB.** The
  base flips these, and it's worth knowing why:
    - `__set_primary_key__ = False` — otherwise it invents an `id`, the database sequence never advances and
      later inserts collide.
    - `__set_foreign_keys__ = False` — a random integer in a FK violates referential integrity. The parent is
      created first and passed explicitly.
    - `__set_relationships__` and `__set_association_proxy__` to `False` — v3 changed them to `True`, and with
      them a single `build()` materialises a whole graph and recurses endlessly on self-referential models.
      They are enabled per concrete factory, never in the base.
    - `__allow_none_optionals__ = False` — by default it randomly emits `None` in `Optional` fields, producing
      tests that fail one run in four without any code change.
    - `__use_defaults__ = True` — without it, columns with defaults get random data instead of the value the
      application would use.
    - `__persistence_method__ = FLUSH` — consistent with §6: `COMMIT` (the default) escapes the SAVEPOINT and
      leaves residue between tests.

### Registering the fixture

- **Register with `register_fixture`, not by hand.** The decorator
  (`polyfactory.pytest_plugin.register_fixture`) accepts `scope`, `autouse` and `name`, and supports two forms:
  decorating the class, or registering it separately with `register_fixture(SomeFactory)` when the factory and
  the test live in different modules. It returns the class itself, so the factory remains usable outside
  pytest. The default name is the class name in `snake_case`.
- **And it must be registered from a `conftest.py`, which is the trap the docs don't mention:**
  `register_fixture` **writes the fixture into the calling module's globals** (via the call stack), and pytest
  only discovers fixtures in ancestor `conftest.py` files and in the test module itself. Decorating the factory
  in the factories module therefore leaves a fixture nobody sees, and the failure shows up as "fixture not
  found" on a name that exists. It is the same mechanism as §2's re-export, and it is solved the same way: the
  registration call goes in a `conftest.py` that is an ancestor of the tests.
- **The generated fixture takes no arguments**, so it **can't depend on the session fixture or any other**: all
  it does is return the class. Mind the `scope` too: a factory registered with session scope over a
  function-scoped DB session returns a class bound to an already closed session.

### The session

- **The session is bound per test, never at class level.** Assigning it at module import leaks state between
  tests and breaks §5's parallelisation. And assigning it **inside a test** is just as harmful in a shared
  suite: the attribute stays written on the class, so the next test using that factory without reassigning it
  works on a closed session and fails with a closed-connection error that doesn't point to the guilty test.
- **`__session__`/`__async_session__` accept a callable, and that is what allows binding nothing.** It is
  resolved at `create_async()` time, not when the class is declared, so it is declared **once in the base**,
  pointing to a resolver that returns the current test's session, and the session fixture is the only one
  writing that value. With that, no concrete factory, no domain `conftest.py` and no test ever mention
  `__async_session__` again. The resolver **raises** when no session is bound: that turns "silently reusing a
  closed session" into an immediate failure.
- **Consequence: something has to bring the session into the test.** Since the factory fixture doesn't drag it
  in, a test naming only a factory runs with nothing bound. Solve it with an `autouse` fixture in the functional
  suite's `conftest.py` that depends on the session and does nothing else — it doesn't enumerate factories, so
  there's no list to maintain — or because the test already asks for `session` for its own assertions. The
  alternative of an `autouse` that walks a list of factories assigning them the session works, but it is a list
  to extend with every new factory, and forgetting it fails at runtime, not in the gate.
- **The test session is opened against the test tenant database** exactly as production opens it
  (`multi-tenant.md` §4), so factories and the app under test see the same data.

### Fields, constraints and relationships

- **Use the semantic helpers instead of scattered lambdas:** `Use` to bound a field, `PostGenerated` to derive a
  value from others already generated (`end` after `start`), `Require` to force the caller to supply a value when
  any random one would be wrong (owner, both ends of a range with a `CHECK`), and `Ignore` to skip generation.
- **A column with `server_default` is declared `Ignore()`.** `__use_defaults__` covers Python defaults, not the
  engine's: if the factory generates a value, the column never exercises its default and the test that thinks
  it is testing it tests the opposite. Left unset, the engine writes it and a `refresh()` reads it.
- **`UNIQUE` constraints must be handled by hand:** Polyfactory generates random values, not sequences, so every
  unique column is declared with `Use` and a counter. Mind the interaction with §5 — under distributed
  execution the counter is per process, so it needs to include the worker id or collisions come back only in CI.
- **A generated value doesn't respect a `CHECK`.** A random date, time or range violates the constraint one run
  in several, and the test fails without anyone changing anything. Those columns are bounded with `Use` or
  delegated to the caller with `Require`.
- **Relationships are declared in the factory, but `__set_relationships__` is not the way for a FK pointing to
  reference data.** Enabling it fabricates a new object for every `relationship()` on the model and inserts it on
  persist: over a FK to a governed catalog that **invents a catalog entry** instead of using one already seeded,
  so the suite silently bloats reference data and any assertion on the catalog's contents starts depending on
  which tests ran before. Enable it only for **children the parent owns** (those that would be cascade-deleted
  with it), and for a FK to a catalog or a shared entity pass the id explicitly.
- **Where that explicit id comes from, since Polyfactory has no `SubFactory`:** in 3.x the field helpers are
  `Use`, `Ignore`, `Require` and `PostGenerated`, and no field composes two factories. Composition is written by
  overriding the child factory's `create_async()`/`build()` and filling in with `kwargs.setdefault(...)` —
  create the parent first, or query the seeded catalog row — so the caller can still pass their own. That
  override is also the only place the relationship is documented, which is why it lives in the factories module
  and not in the test.

### Using the factory in the test

- **`build()` by default; `create_async()` only if the row really has to exist**: it is an order of magnitude
  cheaper and most unit tests persist nothing. For volume, `batch()` and `create_batch_async()` instead of a loop.
- **Never assert on a value the factory generated**, only on those you passed it. And don't assert collection
  lengths: the default bounds are 0 and 5, so a generated list may legitimately be empty; if the test depends on
  the size, pin it in the factory. For snapshots or property-based testing, `__random_seed__`.

### When upgrading

- **This pins behaviour against Polyfactory 3.x.** A major upgrade may move the defaults again — it already
  happened with relationships in v3 — so on upgrade, revalidate this section before accepting the suite. Two
  things here are implementation details, not published contract: that `register_fixture` injects into the
  caller's globals and that the generated fixture takes no arguments. If an upgrade changes them, registration
  from `conftest.py` and the session resolver are exactly what must be rechecked.

## 4. Assertion Rigour in Functional Tests

Don't settle for the status code: validate the full response contract, mapping the JSON and checking it against
the output schema's expected fields, error ones included (`content-type`, `type`, `title`, `status`, `instance`
in a Problem Details). A test that only checks `200` passes just the same when the body is empty, when a field is
missing and when a private field has leaked into the output. **The expected response is written by hand, not
generated with a factory:** if the expected value comes from the same machinery that built the input, a bug in
the factory masks a bug in the endpoint and the test passes green.

## 5. Efficient Execution and Parallelisation

- **Single metadata initialisation:** creating the test tenant database's module schemas and tables is prepared once at
  suite start (`session` scope), never per function.
- **Ready to parallelise:** no mutable global variables and no reliance on file order. If a counter is
  unavoidable, under distributed execution it is per process and needs explicit aggregation. Under distributed
  execution, give each worker its own test database (suffixed with the worker id).
- **The suite runs against a real PostgreSQL and there is no alternative engine.** A local command starts the
  database, and the suite aborts with a readable error if it can't find it. The transport is in-process (ASGI,
  no port).

## 6. Transactional Isolation

Each functional test runs in an isolated transaction on a shared connection, with the session joined to a
SAVEPOINT: the outer transaction never commits, so whatever the code under test flushes or commits is rolled
back when the connection closes on teardown. It removes manual table cleanup and speeds the suite up. Notes:

- **Join the session with `join_transaction_mode='create_savepoint'`**, so a `commit()` in the code under test
  (the session provider's included) releases a SAVEPOINT instead of the outer transaction.
- **Check that the rollback actually works** instead of assuming it: a test commits a row through the app, and
  after the fixture's teardown a fresh connection asserts the row is gone.
- **A fixture without rollback is only good for reads.** If scope constraints force a session that doesn't
  isolate, declare explicitly that it is valid only for read-only paths.

## 7. What a linter can't verify, a test verifies

Some architectural invariants aren't expressible through lint or types: which objects a constructor receives,
which attributes a class retains, whether the file a convention requires exists, whether every router carries
the tenant gate. When one of these has already failed once, write a structural test asserting it.

- **Discover the subjects from the filesystem**, not from a hand-written list: that way a new module is covered
  without editing the test.
- **Assert the discovery found something.** An empty scan turns a parametrised test into a silent no-op: green,
  and verifying nothing.
- **Check that the test fails** on the violation it claims to catch, before accepting it. A guardrail that
  can't fail isn't a guardrail.
