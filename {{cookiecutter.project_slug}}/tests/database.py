"""Naming and safety rules for the disposable test database.

The name is derived, never configured: a configured one could be set to `DB_NAME`
and teardown would then drop the development database.
"""

from pathlib import Path

import anyio.to_thread
import asyncpg
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
{%- if cookiecutter.use_multi_tenant == 'yes' %}
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool
{%- endif %}

from app.core.config import Settings

TEST_DATABASE_PREFIX = 'test_'

# `CREATE DATABASE` runs neither inside a transaction nor from a connection to
# the database being created, so every statement goes through this one.
_MAINTENANCE_DATABASE = 'postgres'

_ALEMBIC_INI = Path(__file__).resolve().parents[1] / 'alembic.ini'


class UnsafeTestDatabaseError(RuntimeError):
    """A database operation was about to target something other than the test database."""


class DatabaseUnreachableError(RuntimeError):
    """The PostgreSQL service the suite needs is not running or cannot be reached."""


async def assert_server_reachable(*, settings: Settings) -> None:
    """Fail early, and legibly, when PostgreSQL is not there.

    Without this the suite still fails — but as a fixture error repeated on every collected
    test, which buries the one fact that matters. Raised as a distinct error so the caller
    can turn it into a clean pytest abort rather than a traceback.
    """
    try:
        connection = await asyncpg.connect(maintenance_dsn(settings=settings))
    except (OSError, asyncpg.PostgresError) as error:
        raise DatabaseUnreachableError(
            f'cannot reach PostgreSQL at {settings.DB_HOST}:{settings.DB_PORT} as '
            f'{settings.DB_USERNAME!r} ({type(error).__name__}: {error}). '
            'The test suite runs against a real database and has no fallback engine — '
            'start the stack with `make start` and run the tests again.'
        ) from error
    await connection.close()


def should_provision(*, reuse: bool, exists: bool, schema_is_current: bool) -> bool:
    """Whether to (re)create the database and run the migration chain.

    Reuse only applies when there is something to reuse *and* it is still current. Asking
    for reuse with no test database present provisions one rather than failing; asking for
    it with a database stamped at an older revision rebuilds it.

    That last condition is what keeps `--reuse-db` honest. Every pytest target in the
    Makefile passes the flag, so without it the first migration to land would leave the gate
    validating the code against a schema the migration chain no longer describes — green,
    and meaningless.
    """
    return not (reuse and exists and schema_is_current)


def alembic_head_revision() -> str | None:
    """The revision the migration chain currently ends at, or None when there are none."""
    return ScriptDirectory.from_config(Config(str(_ALEMBIC_INI))).get_current_head()


async def stamped_revision(*, settings: Settings, name: str) -> str | None:
    """The revision a database is stamped at, or None if unstamped or not yet provisioned."""
    connection = await asyncpg.connect(f'postgresql://{_credentials(settings=settings)}/{name}')
    try:
        return await connection.fetchval('SELECT version_num FROM alembic_version LIMIT 1')
    except asyncpg.UndefinedTableError:
        # No `alembic_version`: the database predates provisioning, so it is
        # stale by definition rather than an error.
        return None
    finally:
        await connection.close()


async def schema_is_current(*, settings: Settings, name: str) -> bool:
    """Whether an existing test database is stamped at the chain's head.

    With no revisions authored yet both sides are None, so a reused database counts as
    current — which is correct: there is nothing it could be behind on.
    """
    return await stamped_revision(settings=settings, name=name) == alembic_head_revision()


def should_drop(*, reuse: bool) -> bool:
    return not reuse


def disposable_database_name(*, configured: str) -> str:
    """Derive the disposable test database name from the configured (development) one."""
    if not configured:
        raise UnsafeTestDatabaseError(
            'DB_NAME is empty, so the test database name would be the bare '
            f'{TEST_DATABASE_PREFIX!r} prefix; set DB_NAME in the environment file.'
        )
    return f'{TEST_DATABASE_PREFIX}{configured}'


def ensure_disposable(*, target: str, configured: str) -> None:
    """Refuse to touch anything but the disposable test database.

    Called right before `CREATE DATABASE` and `DROP DATABASE`, so no destructive statement
    is ever issued against the configured database, whatever produced `target`.
    """
    if target == configured:
        raise UnsafeTestDatabaseError(
            f'refusing to operate on {target!r}: it is the configured database (DB_NAME). '
            'The test database is derived with a prefix and must never coincide with it.'
        )


def _credentials(*, settings: Settings) -> str:
    return f'{settings.DB_USERNAME}:{settings.DB_PASSWORD.get_secret_value()}@{settings.DB_HOST}:{settings.DB_PORT}'


def maintenance_dsn(*, settings: Settings) -> str:
    """A plain libpq DSN for the maintenance database, for asyncpg to connect with."""
    return f'postgresql://{_credentials(settings=settings)}/{_MAINTENANCE_DATABASE}'


def disposable_database_url(*, settings: Settings, name: str) -> str:
    """The SQLAlchemy URL of the disposable test database."""
    return f'postgresql+asyncpg://{_credentials(settings=settings)}/{name}'


async def create_disposable_database(*, settings: Settings, name: str) -> None:
    """Create the test database, replacing any leftover of the same name.

    The drop-then-create is what makes a run that was killed before teardown harmless: the
    next run starts from an empty database instead of inheriting the previous one's rows,
    so per-test isolation never depends on the previous session having exited cleanly.
    """
    ensure_disposable(target=name, configured=settings.DB_NAME)
    connection = await asyncpg.connect(maintenance_dsn(settings=settings))
    try:
        await connection.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await connection.execute(f'CREATE DATABASE "{name}"')
    finally:
        await connection.close()


async def drop_disposable_database(*, settings: Settings, name: str) -> None:
    """Drop the test database, terminating any connection still held against it.

    `WITH (FORCE)` rather than a polite drop: a session that failed mid-test can leave a
    connection open, and without it teardown would fail with "database is being accessed
    by other users" and leave the database behind.
    """
    ensure_disposable(target=name, configured=settings.DB_NAME)
    connection = await asyncpg.connect(maintenance_dsn(settings=settings))
    try:
        await connection.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    finally:
        await connection.close()


async def database_exists(*, settings: Settings, name: str) -> bool:
    connection = await asyncpg.connect(maintenance_dsn(settings=settings))
    try:
        found = await connection.fetchval('SELECT 1 FROM pg_database WHERE datname = $1', name)
    finally:
        await connection.close()
    return found is not None


{%- if cookiecutter.use_multi_tenant == 'yes' %}


class TenantTestEngines:
    """Per-tenant `AsyncEngine` cache for the test suite, disjoint from production's.

    `poolclass=NullPool`: a case dispatched through its own event loop (schemathesis,
    or a request served through this cache) would otherwise reuse a pooled connection
    already attached to a dead loop.
    """

    def __init__(self) -> None:
        self._engines: dict[str, AsyncEngine] = {}

    def add(self, *, db_name: str, url: str) -> AsyncEngine:
        engine = create_async_engine(url, echo=False, poolclass=NullPool)
        self._engines[db_name] = engine
        return engine

    def engine_for(self, db_name: str) -> AsyncEngine:
        return self._engines[db_name]

    async def dispose(self) -> None:
        for engine in self._engines.values():
            await engine.dispose()
{%- endif %}


def _upgrade(url: str, revision: str) -> None:
    config = Config(str(_ALEMBIC_INI))
    # Read back by `database_url()` in migrations/env.py. Without it the chain
    # runs against DB_NAME: `settings` is cached at import.
    config.set_main_option('sqlalchemy.url', url)
    command.upgrade(config, revision)


async def provision_schema(*, url: str) -> None:
    """Build the test schema by running the Alembic chain.

    Not `Base.metadata.create_all`: creating tables from ORM metadata would leave the
    migrations unexercised. With no revisions authored yet the chain is a no-op.

    Run in a worker thread because Alembic's `command` API is synchronous and
    `migrations/env.py` calls `asyncio.run`, which raises if a loop is already running.
    """
    await anyio.to_thread.run_sync(_upgrade, url, 'head')
