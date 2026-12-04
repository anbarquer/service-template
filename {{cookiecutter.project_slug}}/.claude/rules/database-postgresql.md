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
  - "**/*.sql"
---

# One PostgreSQL schema per module

A module-first monolith that may later split into services needs the module boundary to be checkable in the
database, not only in the code. The technique: **every module owns a PostgreSQL schema** named after it
(`invoices`, `customers`, `catalog`), and all of that module's tables, functions and triggers live in it. It is
the same idea an import linter applies to code, applied to the catalog: "which tables belong to this module?" is
answered with `information_schema.tables WHERE table_schema = 'invoices'`, not by reading every model file.

Tenants are a separate axis: each tenant has its own database (`multi-tenant.md`), and every tenant database
contains the same set of module schemas.

## 1. Declaring the schema in the model

- **Each module declares its schema once**, as a constant in its model module, and every model in that module
  uses it in `__table_args__`. Tables carry no module prefix: the schema is the prefix.
- **A `ForeignKey` never leaves its module's schema**, and it is fully qualified with `schema.table.column`
  even so. Unqualified, it resolves through `search_path`, which is exactly the ambiguity the schema exists
  to remove.
- **Modules never reference each other with a FK.** A row of another module is referenced by the identifier
  that module publishes, in a column typed as that identifier and without `ForeignKey` (`sqlalchemy-orm.md`
  §1). Keeping the seam FK-free is what lets a module be extracted without rewriting its tables.
- **Everything shares one declarative `MetaData`**, so Alembic sees the whole model.
- **Table names avoid SQL reserved words** (`order`, `user`, `group`): every raw query would have to quote
  them.

```python
SCHEMA = 'invoices'
_LIVE_ROWS = text('deleted_at IS NULL')


class Invoice(BaseWithId, SoftDeleteMixin):
    __tablename__ = 'invoice'
    __table_args__ = (
        Index('uq_invoice_number', 'number', unique=True, postgresql_where=_LIVE_ROWS),
        {'schema': SCHEMA},
    )

    number: Mapped[str] = mapped_column(String(30), nullable=False)
    # Published id of the customers module: modules share no FK.
    customer_id: Mapped[UUID] = mapped_column(index=True, nullable=False)


class InvoiceLine(BaseWithId):
    __tablename__ = 'invoice_line'
    __table_args__ = {'schema': SCHEMA}

    invoice_id: Mapped[int] = mapped_column(ForeignKey('invoices.invoice.id'), index=True, nullable=False)
```

`Base.metadata.tables` is keyed by the qualified name: `metadata.tables['invoices.invoice']`, not `['invoice']`.

## 2. Never rely on `search_path`

- **All SQL names the schema:** models (via `__table_args__`), `ForeignKey` strings, `text(...)` queries, and the
  bodies of functions and triggers (`FROM invoices.invoice`). The connection's `search_path` stays at its
  default and no code changes it.
- **Functions and triggers live in their module's schema** (`invoices.check_invoice_is_balanced()`), and are
  created by the module's own migrations.
- **`public` holds only genuinely cross-cutting infrastructure**: extensions (`CREATE EXTENSION`) and types or
  general-purpose functions that mention no module table. No module table lives in `public`.
- **Per-schema grants are available but optional.** A role per module with `USAGE` only on its own schema turns
  a cross-module query into a permission error; use it when a module is about to be extracted, not as the
  primary check (§7 is).

## 3. Alembic

- **`include_schemas=True`** in `env.py`, or autogenerate only sees the default schema and keeps proposing to
  create tables that already exist.
- **Autogenerate does not create schemas.** A module's first revision starts with
  `op.execute('CREATE SCHEMA IF NOT EXISTS invoices')`, and its `downgrade()` drops it.
- **Keep `alembic_version` in one known place** (`version_table_schema='public'`), not in whichever schema
  happens to be first in `search_path`.
- **Index and constraint names are unique per schema**, and the naming convention derives them from the table
  name, so two modules can each have an `ix_item_name` without clashing.
- **Moving a table between modules is a new revision:** `ALTER TABLE ... SET SCHEMA` is a catalog change, not a
  row rewrite. Renaming an applied table is likewise a new revision, never an edit to a merged one
  (`sqlalchemy-orm.md` §6).
- **A schema migration is applied to every tenant database**, never to just one: always through the tenant
  migration runner, never a bare `alembic upgrade head` against a single database.

## 4. Moving tables: the function does not follow

A trigger follows its table when the table is renamed or moved to another schema, but the **function** it
executes does not: it stays in the schema where it was created, with its old body. A function that still says
`FROM old_schema.invoice` keeps existing and **fails on the next INSERT**, not during the migration — the error
appears much later and does not mention the move that caused it.

When moving or renaming tables, in the same revision: recreate the function in the new schema with the new
names, **re-point the trigger** (`DROP TRIGGER` + `CREATE TRIGGER ... EXECUTE FUNCTION <new>`) and drop the old
function. If the trigger is a `CONSTRAINT TRIGGER ... DEFERRABLE INITIALLY DEFERRED`, recreate it with those same
clauses, or the invariant starts being enforced row by row instead of at COMMIT, and anything that seeds a full
cluster of rows inside one transaction starts failing.

## 5. What breaks in the tests if you forget something

- **Raw SQL always names the schema** (`text('SELECT id FROM invoices.invoice_status LIMIT 1')`); without it,
  it does not resolve.
- **A query over tables does not see an empty or orphan schema.** Keep a test asserting that a freshly migrated
  database contains exactly `public` plus one schema per module found in the codebase (discovered from the
  filesystem, `testing.md` §7), and no table in `public`.
- **If the suite reuses its test database between runs, rebuild it by revision, not by table names:** compare
  the applied Alembic revision against the head of the chain, so a migration that moves tables rebuilds it on
  its own. Beware the opposite case: **editing the body of a revision without changing its identifier rebuilds
  nothing**, because the applied revision is still the same — drop the test database by hand.

## 6. Checklist for the first model of a new module

1. The schema is the module's name, unabbreviated, declared once as a constant in the module.
2. Every model sets `{'schema': SCHEMA}` in `__table_args__`; table names carry no prefix.
3. Every `ForeignKey` is fully qualified and points inside the module (`invoices.invoice.id`); a reference to
   another module is a typed identifier column without FK.
4. The module's first revision creates the schema; any function or trigger it needs lives in that schema.
5. Nothing to register for the boundary tests: they discover modules from the filesystem.
6. Run `alembic revision --autogenerate` against an empty database and **read the diff**: every `create_table`
   carries `schema=` with the module's name.

## 7. Verifying isolation between modules

Which module owns which table:

```sql
SELECT table_schema AS module, table_name
FROM information_schema.tables
WHERE table_type = 'BASE TABLE' AND table_schema NOT IN ('pg_catalog', 'information_schema')
ORDER BY 1, 2;
```

And what the schema alone does not stop: **a FK from one module into another**. PostgreSQL allows it, so a
test asserts there is none. Verify it at two layers — on the SQLAlchemy metadata (no database needed; each FK's
source and target `schema` must be equal) and on the schema Alembic actually applies — because a hand-written
migration can diverge from what the model declares:

```sql
SELECT conrelid::regclass AS source, confrelid::regclass AS target
FROM pg_constraint c
JOIN pg_class s ON s.oid = c.conrelid
JOIN pg_class t ON t.oid = c.confrelid
WHERE c.contype = 'f' AND s.relnamespace <> t.relnamespace;
```

The query must return no rows.
