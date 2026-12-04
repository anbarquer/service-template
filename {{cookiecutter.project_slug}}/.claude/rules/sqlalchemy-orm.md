---
paths:
  - "**/model.py"
  - "**/models.py"
  - "**/model/**/*.py"
  - "**/models/**/*.py"
  - "**/repository.py"
  - "**/repositories.py"
  - "**/repository/**/*.py"
  - "**/repositories/**/*.py"
  - "**/db/**/*.py"
  - "**/database/**/*.py"
  - "**/persistence/**/*.py"
  - "**/session.py"
  - "**/alembic/**"
  - "**/migrations/**"
  - "**/alembic.ini"
  - "**/factories.py"
  - "**/factories/**/*.py"
  - "**/conftest.py"
---

# SQLAlchemy 2.0 (Async), ORM and Efficient Database Design

Data access must be performant, explicit, typed and decoupled from business rules. Assume async SQLAlchemy
2.0 on PostgreSQL, with one database per tenant (`multi-tenant.md`) and one schema per module
(`database-postgresql.md`). Who holds the `AsyncSession` across
layers: `layering-di.md`.

## 1. Entity Modelling (Schema and Typing)

- **Anaemic models:** the model is only the structural mapping of the table. `@property`, `@validates`,
  class methods or any domain logic are forbidden; their only home is the service. "Logic close to the
  model" here means "inside the module", not inside the class. The prohibition applies to the **domain
  entity**: the shared declarative base and its mixins may expose what belongs to the mapping itself (the PK
  value, whether the row is soft-deleted), because that is not business logic and lives in no domain.
- **`Mapped[T]` + `mapped_column()`** always; the old `Column()`-only style is forbidden.
- **Every model declares its module's schema** in `__table_args__`, table names carry no module prefix, and
  every `ForeignKey` is fully qualified and stays inside the module (`invoices.invoice.id`). Nothing relies on
  `search_path`. Mechanics, Alembic and testing traps in `database-postgresql.md`.
- **Explicit limits** on text (`String(255)`, `String(50)`), not generic `String()`/`Text`.
- **`naming_convention` on the shared declarative base's `MetaData`, declared once.** SQLAlchemy doesn't name
  pk/fk/uq/ck by default and the engine ends up inventing the name. It also applies to **implicit**
  constraints (`primary_key=True`, `unique=True`, inline check, FK). Two traps: the
  `ck_%(table_name)s_%(column_0_name)s` template **collides** with two checks on the same column (and
  `Boolean`/`Enum(create_constraint=True)` trigger it) — name that constraint in `__table_args__` or use
  `%(constraint_name)s`, which forces naming all of them — and the convention **is not retroactive**: it is
  resolved when emitting DDL, so it doesn't touch what already exists.

```python
NAMING_CONVENTION = {
    'ix': 'ix_%(column_0_label)s',
    'uq': 'uq_%(table_name)s_%(column_0_name)s',
    'ck': 'ck_%(table_name)s_%(column_0_name)s',
    'fk': 'fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s',
    'pk': 'pk_%(table_name)s',
}
```

  It produces `pk_invoice`, `uq_invoice_line_sku`, `ck_invoice_line_quantity` and
  `fk_invoice_line_invoice_id_invoice`, and the benefit pays off in every incident: an `IntegrityError`
  mentioning `fk_invoice_line_invoice_id_invoice` already names table, column and referenced table without
  opening the schema. An engine-generated name can't be written in a migration or recognised in an error, and it
  changes with the backend.
- **The convention only names what SQLAlchemy recognises as a column constraint.** An invariant modelled as
  `Index(..., unique=True, postgresql_where=...)` (partial uniqueness) is not a `UniqueConstraint` for the
  `uq` template, so the template never touches it: the name is written by hand in `__table_args__`, like any
  other explicit index or constraint. Likewise a hand-written `CONSTRAINT TRIGGER` in a migration for an
  invariant neither a `CheckConstraint` nor a unique index can express (e.g. "at most one active row per FK,
  depending on a condition on another column"): it goes through neither `naming_convention` nor
  `autogenerate`, so its name and body are solely the responsibility of whoever writes the revision. The real
  risk of the `ck` template is the other way round: if one of these invariants is later expressed with a
  `CheckConstraint`, two checks on the same column collide by name unless named explicitly in
  `__table_args__` — the template doesn't warn, it just overwrites the previous name.
- **Explicit enums**, in three forms depending on what the value must do:
  `sa.Enum(MyEnum, name='my_enum', schema=SCHEMA, native_enum=True, create_type=False)` in PostgreSQL (the
  migration creates the type in the module's schema; without `schema=` the column looks for it in `public`);
  bounded `String` + named `CheckConstraint` when
  portability is wanted or the contract fixes the set; and a catalog table with FK when the value carries
  **business ordering** or its own metadata, because an `ORDER BY` can't come from a literal without writing
  the order into the query (§9).
- **Integrity in the database, not in code:** `CheckConstraint`/`UniqueConstraint` in `__table_args__`. A
  uniqueness rule is backed by a unique index, not just by the service.
- **The column that orders a catalog is `SmallInteger` and `unique`.** It defines the set's total order — what
  an `ORDER BY` promises when the contract says "by priority" — and two rows with the same value make it
  ambiguous. The default width of a `Mapped[int]` may be 64 bits if the declarative base maps it that way;
  for a three-row table, declare it.
- **Mandatory, engine-set timestamps:** `server_default=func.now()` on `created_at`, plus
  `onupdate=func.now()` on `updated_at`.
- **The published identifier can't be a sequence:** an auto-increment integer reveals volume and allows
  enumeration. The contract's identifier is a **time-ordered** UUID (UUID PK, or a compact internal PK plus a
  unique, indexed public UUID column), and the chosen form applies to every entity. UUID **v4 as PK is the
  bad option** (it destroys B-tree locality), and the version the engine generates must be the one the
  contract publishes: `gen_random_uuid()` is v4, and `uuidv7()` only exists natively from PostgreSQL 18 — on
  earlier versions you need your own function or to generate it in the application. Decide once which of the
  two forms to use, document it where the other architecture decisions live, and apply it to every
  entity the contract publishes. A catalog (§9) is excluded: it is published by its `codename`, and its
  integer PK never leaves the database, so it needs no public column.
- **Modules never reference each other with a `ForeignKey`.** A column storing another module's identifier
  is typed as that identifier. If the other module publishes
  a UUID, the column is `uuid`, not `String(n)`: the database then rejects what isn't an identifier, instead of
  accepting it and failing later when crossing the seam — or not failing — and normalises the representation,
  so the same identifier written two ways stops being two different values. **No `server_default` generating
  it**: it points to a row that already exists, it mints nothing, and a default would fill it with an
  identifier pointing at nobody. The HTTP edge still receives the path string, and the repository parses it at
  **its** edge: a malformed identifier resolves as "nothing there" — empty page, domain error — never as a
  database syntax error turned into a 500. With no `FOREIGN KEY` across the seam, the type is the only thing
  left to defend the column.
- **PK and timestamps are inherited** from a common declarative base, never redeclared per entity. If an
  entity skips that inheritance (a table owned by an external system), a comment in its model states the
  constraint that forces it — not the decision or where it was made — because without that note the next
  reader "fixes" it.
- **Soft delete applied in the query:** set `deleted_at` + `flush()`, never `session.delete()`. Exclusion is
  applied **centrally** (a listener), not with a `WHERE deleted_at IS NULL` repeated in every repository, with
  an explicit *opt-out* for history — except in the three positions the listener doesn't reach and the
  predicate is written by hand (§10). **Not everything inherits it:** a reference catalog stays out, and §9
  explains what counts as a catalog and what giving it soft delete breaks.
- **One model module, one owner.** Approaching a dozen entities isn't "a long file", it is a module doing two
  things: promote it to a `model/` subpackage or split it in two (new tag, module and suite), never for file
  convenience.
- **Predictable names:** singular `PascalCase` class (`InvoiceLine`), singular `snake_case` table
  (`invoice_line`), never an SQL reserved word, without a module prefix — the schema already scopes it — singular scalar relationship, plural collection.
- **One meaning for "no text":** `NULL` (`Mapped[str | None]`), and the empty string is normalised to `NULL`
  at the HTTP edge. Under `UNIQUE` they are not equivalent.

## 2. Radical N+1 Prevention and Relationship Management

- **Mandatory eager loading when loading entities:** *lazy loading* doesn't work in async and raises
  `MissingGreenlet`. Loading is made explicit in the query: `selectinload()` for collections (1-to-N, N-to-N)
  and `joinedload()` **exclusively** for 1-to-1 and N-to-1.
- **Without entities, the same prevention with one query per level:** when the read projects columns (§3)
  there is no relationship to load, and the equivalent of `selectinload()` is a second projected query over
  the child collection, filtered by the parents' ids (`= ANY(:ids)`, §3) and grouped into a `dict` by FK. Never
  one query per parent. The child query carries a deterministic `ORDER BY` with the PK as tie-breaker: the
  grouping preserves arrival order, and that is the only order the collection will have.
- **Global eager loading is forbidden:** never `lazy='joined'`/`lazy='selectin'` on `relationship()`. The
  strategy is decided in the query (in the repository via `.options()`).
- **Always define relationships with `lazy='raise_on_sql'`**, so an accidental N+1 fails.
- **Explicit cascades:** `cascade='all, delete-orphan'` only if the child depends 100% on the parent **and is
  not soft-deletable**: `delete-orphan` issues a real `DELETE`. A soft-deletable child is retired by setting
  its `deleted_at` in the same repository method that retires the parent.

## 3. Extreme Query Performance (Repository Layer)

- **A read that ends in a DTO projects exactly the columns that DTO needs.** Mandatory for collections, pages
  and enrichment by id set; optional for a single-row detail, because the gain is microseconds and the entity
  reads better. A `load_only()` always goes with `raiseload=True`: in async, the column left out would be
  lazily loaded when touched and raise `MissingGreenlet`. The DTO coming out of a projection is built without
  validation, and its tests are in §5.

  "Only the fields needed" can mean two different things in SQLAlchemy, and only one removes the per-row
  cost:

  | Form | Returns | Per-row cost | When to use it |
  |---|---|---|---|
  | `select(Model)` | Full ORM entities | Highest: instance state, identity map and every column, long texts included | When the entity will be modified and `flush()`ed (writes), and for a single-row detail |
  | `select(Model).options(load_only(Model.name, ...))` | ORM entities with fewer columns | Almost the same: fewer bytes, same per-entity cost | A write that doesn't need a heavy column |
  | `select(Model.id, Model.name, ...)` | Typed rows (`Row[tuple[int, str, ...]]`) | Lowest: no identity map or instance state | Every read that ends in a DTO |

- **Engine-level bulk:** `update(Model).where(...).values(...)` and `delete(Model).where(...)`. Iterating a list
  and deleting or updating record by record is forbidden.
- **Never an unbounded read** on a table that can grow: `.limit()`/`.offset()`, or keyset pagination with `>`
  on an indexed column for large volumes (keyset needs a cursor envelope instead of `page`/`pages`: a contract
  decision, declared in the spec).
- **Every paginated `ORDER BY` ends in the primary key**, after whatever criteria the request brought: without
  a unique final key, consecutive pages repeat or lose rows (`openapi-design.md` §13).
- **Existence:** `select(1).where(...).limit(1)` or `exists()`; never `count()` or `len(result.all())`.
- **A variable-length list of identifiers goes in as an array, not an `IN`:**
  `Model.col == any_(bindparam('ids', value=ids, type_=ARRAY(T)))`. An expanded `IN` renders one parameter per
  value, so every distinct length is a distinct SQL text and the driver doesn't reuse the prepared statement;
  the array leaves a single text for any length. Always declare the array type (`ARRAY(UUID)`,
  `ARRAY(INTEGER)`): a UUID array rendered as a literal becomes `ARRAY['...']`, which PostgreSQL types as
  `text[]` and won't compare against a `uuid` column.
- **Explicit `index=True`** on `WHERE` and `ORDER BY` columns and on `JOIN` FKs.
- **`result.scalars().all()` when loading entities**, and `.unique()` is mandatory if the query has a
  `joinedload()` on a collection. A projection is consumed with `.all()` or `.tuples()`.
- **A reusable query is a repository fragment, not a model method:** extract what repeats as a chainable
  method on the repository itself, taking a `Select` and returning another
  (`_with_common_filters(stmt, *, filters=...)`), without touching the session. It is the default mechanism,
  and enough for any business filter.
- **No query helper resolves a column name from a string.** A `filter_by(**kwargs)`, an
  `ilike(field_name, ...)` or an `in_(field_name, ...)` using `hasattr`/`getattr` silently drops the predicate
  whose field doesn't exist. Criteria go in as column expressions, which the type checker does verify.
- **A business phrase read by several queries is defined once, as column expressions:** a tuple of
  `ColumnElement[bool]` in the repository (`_ACTIVE_CRITERIA = (Model.status.in_(...), ...)`) consumed equally
  by the fragment that loads entities and by projections (`.where(*_ACTIVE_CRITERIA)`). A
  chainable method is tied to a `select(Model)`, and if the projection rewrites the phrase on its own, the two
  versions diverge without any test noticing. It is the mechanical form of what §10 asks you to compare by
  hand.
- **Arithmetic and aggregates are done by SQL:** `values(hits=Model.hits + 1)`, `func`, subqueries and CTEs.
  Reading, summing in Python and writing back loses updates under concurrency.

## 4. Connection and Transaction Lifecycle with FastAPI

- **The repository never creates, opens or closes the session:** it receives it passively
  (`__init__(self, session: AsyncSession)`), already connected to the tenant's database.
- **The session provider is the only one that commits** (`layering-di.md` §1, with its `scope='function'`). If
  several repositories are involved, they share the **same** `AsyncSession` instance (Unit of Work) to
  guarantee atomicity.
- **`IntegrityError`/`DBAPIError` are caught in the repository** and translated to a domain exception before
  bubbling up to the API. The repository `flush()`es after a write that can violate a constraint, so the error
  surfaces there and not at commit. Never expose SQL traces in an HTTP response.
- **A deferred constraint fires at `COMMIT`**, which happens in the session provider, outside every
  repository: the provider translates an `IntegrityError` raised by `commit()` into the domain conflict
  exception, or the client gets a 500 for what is really a 409.

## 5. Absolute Decoupling: Pydantic V2 vs ORM Models

- **ORM models don't leave the repository:** neither the service nor the controller ever holds one.
- **The repository returns Pydantic DTOs**, built by one of two routes depending on what the query returns
  (§3):
  - **Entity → `MySchema.model_validate(orm_object)`**, with `from_attributes=True` in `model_config`: the
    single-row detail.
  - **Projected row → `MySchema.model_construct(...)`**: collections, pages and enrichments. Validating values
    that already come from typed columns protects against nothing and, in a listing with nested collections,
    is one of the most expensive items of the request. Three conditions: the values come from typed columns;
    the conversion the validator did implicitly is written explicitly (a `Numeric` arrives as `Decimal`, not
    `float`); and a comment next to the construction says why it isn't validated. The type checker doesn't
    check `model_construct` arguments, so every projection gets a test that checks the DTO comes out complete:
    a field added to the schema and forgotten in the `select` is caught by nobody else.
- **No lazy serialisation:** the output schema matches exactly what the query hydrated, or touching an unloaded
  relationship triggers `raise_on_sql`.

## 6. Deterministic Migrations (Alembic)

- **Altering the schema by hand is forbidden:** change the model and generate the revision with
  `alembic revision --autogenerate`.
- **Mandatory human review:** autogenerate interprets a rename as `drop_column` + `add_column` and loses the
  data. Review it and fix it with `op.alter_column(new_column_name=...)`.
- **Pass `existing_type`/`existing_nullable`** when altering columns.
- **`downgrade()` always coherent**, never empty or `pass`. Backfills go in a revision separate from schema
  ones, with `op.execute()`/`op.get_bind()`, and **never** import the ORM models: the model's schema evolves,
  the migration's stays frozen.
- **Revisions name the module schema explicitly** (`schema=` in `op.*` calls, qualified names in
  `op.execute()` SQL), and run once per tenant database (`database-postgresql.md` §3).
- **`target_metadata = Base.metadata`** in `env.py`, so Alembic speaks the same `naming_convention` as the
  model (§1). Without it, autogenerated names diverge between environments.
- **A constraint name is passed resolved or not at all.** The trap is the unwrapped literal when the template
  includes `%(constraint_name)s`: it is expanded *inside* it and the operation ends up targeting a name that
  doesn't exist. `drop_constraint` can't guess it, which is why the convention is what makes a `downgrade()`
  writable.

```python
op.create_unique_constraint(None, 'invoice_line', ['sku'], schema='invoices')  # the convention fills it in
op.drop_constraint(
    op.f('fk_invoice_line_invoice_id_invoice'), 'invoice_line', schema='invoices', type_='foreignkey'
)  # wrapped
```

- **Explicit model registration, not auto-discovery:** `env.py` imports each module's model — file or package
  (§1), and if it is a package its `__init__.py` re-exports every entity by name, because what Alembic sees is
  whatever ends up imported. A missing model is invisible to Alembic and its table is never created (not even
  in the test database). The external-table exception is flagged in **both** files.
- **Clean history before merging, immutable after:** a branch lands on `main` as a single revision; whatever
  has already been applied in a shared environment is fixed with another revision on top.

## 7. Engine, Pool and Connection Configuration

- **One `AsyncEngine` per database, created in the `lifespan`** and never inside a dependency or per request:
  that exhausts connections and discards the pool. With one database per tenant that means one engine per
  tenant (`multi-tenant.md` §4, which also covers sizing).
- **Explicit pool:** `pool_size`, `max_overflow`, `pool_timeout` and `pool_pre_ping=True` in production.
- **`expire_on_commit=False`** on the `async_sessionmaker`: in async, the implicit refresh after commit
  triggers `MissingGreenlet` or `raise_on_sql`.
- **`TIMESTAMP(timezone=True)`** always, never naive. In Python `datetime.now(tz=UTC)`, never
  `datetime.utcnow()` (Ruff's `DTZ` rule).
- **And that `datetime.now(tz=UTC)` is written once, in a core clock module** exposing `utc_now()`, a `Clock`
  alias and a `get_clock` dependency, which no module redeclares: a repository needing the current instant
  receives a `Clock` through its constructor — with `utc_now` as the default for whoever builds it outside a
  request — and never reads the system clock on its own. Two consequences that are easy to miss: the
  dependency **fixes the instant for the whole request**, so two filters
  resolved in the same request can't disagree about which rows are current; and the clock module **doesn't
  import FastAPI** — a dependency is just a callable; `Depends(get_clock)` is written by the consumer — which
  lets the ORM base and any repository import it without dragging the HTTP layer somewhere its import contract
  forbids.

## 8. Session Concurrency and Safety

- **`AsyncSession` is neither thread-safe nor concurrency-safe:** sharing it between coroutines with
  `asyncio.gather()` is forbidden. Each task opens its own from the same tenant's session factory.
- **`flush` vs `commit`:** the repository may `flush()` to materialise IDs or validate constraints; `commit()`
  belongs to the use-case boundary, never to the repository.
- **Read-modify-write needs explicit locking** (closing a ticket, consuming a quota), inside the repository: an
  `UPDATE ... WHERE <expected state>` whose affected row count identifies the winner (0 = someone else got
  there first), or `select(...).with_for_update()` when you must read to decide — `nowait=True` if a user is
  waiting (an immediate error beats a hanging request), `skip_locked=True` for background work consumption, and
  `of=` to lock only the relevant table when the query joins several. The lock lasts until the use case
  commits, so keep the locked section short.

```python
select(Ticket).where(Ticket.id == ticket_id).with_for_update(nowait=True)
update(Ticket).where(Ticket.id == ticket_id, Ticket.status == 'OPEN').values(status='CLOSED')
```

## 9. A reference catalog does not inherit `SoftDeleteMixin`

A **catalog** is a table whose rows are seeded by the migration that creates it, that other entities point to
by FK, and that nobody edits at runtime: statuses, types, levels, countries, days of the week. It is not the
same as a table that *looks* like a catalog by its shape (`codename`/`name`), and the test is not the shape:
**it is who writes the rows**. If a migration writes them, it is a catalog. If the application, a seed script
or a sync with an external system writes them, it is an entity like any other and keeps soft delete.

**A catalog does not inherit `SoftDeleteMixin`** — and therefore has no `deleted_at` column — and the reason is
how the centralised exclusion of §1 is applied. The listener adds the criterion to **every** entity in the
statement that inherits the mixin, not just the one in the `select()`, and for an entity reached through a
`JOIN` the predicate lands in the **`ON`** clause, not the `WHERE`:

```sql
-- With the mixin on the catalog: the JOIN is inner, because the FK is NOT NULL
FROM support.ticket JOIN support.priority ON priority.id = ticket.priority_id AND priority.deleted_at IS NULL
WHERE ticket.deleted_at IS NULL
```

In a `LEFT OUTER JOIN` that would be harmless — the left row survives with `NULL`s on the right — but in an
inner `JOIN` it removes the whole left row. Setting `deleted_at` on **one** catalog row makes **every** row
referencing it vanish from the listing, from the pagination `COUNT` and from the detail. No exception, no log
and no metric: the envelope's `total` simply returns less. It shows up as "records are missing", which is
almost impossible to attribute without reading the generated SQL.

- **Retiring a reference value is a migration, not a `deleted_at`.** In the same revision, re-point child rows
  to a surviving value and then delete the row; or keep the row and stop offering the value in the contract,
  which is cheapest when the set is already closed by the contract itself.
- **The corollary applies to a table that does keep soft delete.** If a soft-deletable entity is reached
  through a `JOIN` and its children must survive its retirement, that join is `LEFT OUTER`, and whoever writes
  it handles the `None` on the other side.
- **What a catalog does inherit is the PK and timestamps** (§1). Not being soft-deleted doesn't take it out of
  the common declarative base.

## 10. How far the soft-delete listener reaches

The centralised exclusion of §1 is a `do_orm_execute` hook that adds
`with_loader_criteria(SoftDeleteMixin, ...)` to the statement. It covers the `select()` entity, those coming in
through `JOIN` and relationship loads — that is, the vast majority of queries, which is why it remains the
default mechanism. **There are three positions it doesn't reach, and in all three the predicate is written by
hand**, because the failure isn't an error but extra rows:

- **A statement that isn't a `SELECT`.** The listener checks `execute_state.is_select`, so a bulk
  `update(Model).where(...)` or `delete(Model).where(...)` (§3) receives nothing.
- **Any subquery inside the statement:** an `exists()`, an `.exists()` on a `select`, a `.subquery()`, a
  `.cte()` or a scalar subquery. The criterion applies to the enclosing statement's entities, not to the
  anonymous inner `select`, so an entity appearing only there stays unfiltered.
- **An explicit `execution_options(include_deleted=True)`**, which is the intended *opt-out* for history and
  not a forgotten position — but it counts the same: from there on, filtering is the caller's job.

```python
# The subquery doesn't inherit the criterion: without the last line, a
# soft-deleted membership still matches
exists().where(
    Membership.team_id == Team.id,
    Membership.user_id == user_id,
    Membership.ended_at.is_(None),
    Membership.deleted_at.is_(None),
)
```

The omission doesn't empty the page, it widens it, and a deleted row that keeps appearing reads as correct
data. Practical consequences:

- **Every subquery over a soft-deletable entity carries its `deleted_at.is_(None)` and a one-line comment**
  saying why it is repeated: without it, the next reader deletes it as redundant — which is exactly what §1's
  rule, read alone, suggests.
- **The test proving a subquery filters is written with a soft-deleted row, not just a missing one.** A test
  that only checks "no membership matches nothing" passes with or without the predicate; the one that
  soft-deletes an open membership is the only one that tells them apart.
- **Two queries expressing the same business phrase must agree:** define it once as column expressions (§3)
  and have the `select()` and the `EXISTS` both consume it.
