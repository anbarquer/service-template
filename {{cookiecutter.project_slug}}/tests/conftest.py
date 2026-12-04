import logging
from collections.abc import AsyncGenerator{% if cookiecutter.use_multi_tenant == 'yes' %}, Callable{% endif %}, Iterator

import pytest
import pytest_asyncio
from faker import Faker
from fastapi import {% if cookiecutter.use_multi_tenant == 'yes' %}Depends, {% endif %}FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings
{%- if cookiecutter.use_multi_tenant == 'yes' %}
from app.core.context import TenantContext
from app.core.database.orm import build_session_factory
{%- endif %}
from app.core.database.session import get_session
from app.core.readiness import Probe, get_dependency_probes
{%- if cookiecutter.use_multi_tenant == 'yes' %}
from app.core.tenancy import resolve_tenant
{%- endif %}
from tests.database import (
{%- if cookiecutter.use_multi_tenant == 'yes' %}
    TenantTestEngines,
{%- endif %}
    create_disposable_database,
    database_exists,
    disposable_database_name,
    disposable_database_url,
    drop_disposable_database,
    provision_schema,
    schema_is_current,
    should_drop,
    should_provision,
)
from tests.factories import bind_factory_session


def _announce(config: pytest.Config, message: str) -> None:
    # Not `print`: pytest's capture swallows it on the normal run, which is
    # the only run where this warning matters.
    reporter = config.pluginmanager.get_plugin('terminalreporter')
    if reporter is not None:
        reporter.write_line(f'[test-database] {message}')


# The name is derived, never configured, so it cannot collide with DB_NAME.
# The schema comes from the Alembic chain, not from a list of models here.
_TEST_DATABASE_NAME: str = disposable_database_name(configured=settings.DB_NAME)
_TEST_DATABASE_URL: str = disposable_database_url(settings=settings, name=_TEST_DATABASE_NAME)

# A real pool, safe only while the event loop is session-scoped: an asyncpg
# connection dies if reused from another loop. Pre-ping drops stale ones.
_test_engine: AsyncEngine = create_async_engine(_TEST_DATABASE_URL, echo=False, pool_pre_ping=True)

# Schemathesis dispatches each case through a fresh blocking portal, so a pooled
# connection from a previous case is already attached to a dead event loop.
_contract_test_engine: AsyncEngine = create_async_engine(_TEST_DATABASE_URL, echo=False, poolclass=NullPool)


@pytest_asyncio.fixture(scope='session', autouse=True)
async def initialize_test_database(pytestconfig: pytest.Config) -> AsyncGenerator[None]:
    """Create the test database and its schema for the session, then destroy both."""
    reuse: bool = bool(pytestconfig.getoption('--reuse-db'))
    exists: bool = await database_exists(settings=settings, name=_TEST_DATABASE_NAME)
    current: bool = exists and await schema_is_current(settings=settings, name=_TEST_DATABASE_NAME)

    if should_provision(reuse=reuse, exists=exists, schema_is_current=current):
        if reuse and exists and not current:
            _announce(
                pytestconfig,
                f'test database {_TEST_DATABASE_NAME!r} is stamped at an older revision than the '
                'migration chain — rebuilding it despite --reuse-db.',
            )
        await create_disposable_database(settings=settings, name=_TEST_DATABASE_NAME)
        await provision_schema(url=_TEST_DATABASE_URL)
    else:
        _announce(pytestconfig, f'reusing existing test database {_TEST_DATABASE_NAME!r} (schema up to date).')

    yield

    await _test_engine.dispose()
    await _contract_test_engine.dispose()
    if should_drop(reuse=reuse):
        await drop_disposable_database(settings=settings, name=_TEST_DATABASE_NAME)
    else:
        _announce(pytestconfig, f'keeping test database {_TEST_DATABASE_NAME!r} for the next --reuse-db run.')
{%- if cookiecutter.use_multi_tenant == 'yes' %}


@pytest_asyncio.fixture(scope='session')
async def tenant_test_engines(
    pytestconfig: pytest.Config, initialize_test_database: None
) -> AsyncGenerator[TenantTestEngines]:
    """A `NullPool` engine per configured tenant, keyed by its `db_name`.

    The first tenant reuses the database `initialize_test_database` provisioned;
    only the remaining ones are created here.
    """
    reuse: bool = bool(pytestconfig.getoption('--reuse-db'))
    engines: TenantTestEngines = TenantTestEngines()
    engines.add(db_name=settings.TENANTS[0].db_name, url=_TEST_DATABASE_URL)

    extra_tenants = settings.TENANTS[1:]
    for tenant in extra_tenants:
        name: str = disposable_database_name(configured=tenant.db_name)
        url: str = disposable_database_url(settings=settings, name=name)
        exists: bool = await database_exists(settings=settings, name=name)
        current: bool = exists and await schema_is_current(settings=settings, name=name)
        if should_provision(reuse=reuse, exists=exists, schema_is_current=current):
            await create_disposable_database(settings=settings, name=name)
            await provision_schema(url=url)
        else:
            _announce(pytestconfig, f'reusing existing test database {name!r} (schema up to date).')
        engines.add(db_name=tenant.db_name, url=url)

    yield engines

    await engines.dispose()
    if should_drop(reuse=reuse):
        for tenant in extra_tenants:
            await drop_disposable_database(settings=settings, name=disposable_database_name(configured=tenant.db_name))
{%- endif %}


@pytest_asyncio.fixture
async def connection() -> AsyncGenerator[AsyncConnection]:
    async with _test_engine.connect() as conn:
        yield conn


@pytest_asyncio.fixture
async def session(connection: AsyncConnection) -> AsyncGenerator[AsyncSession]:
    # Isolation via SAVEPOINT: the outer transaction never commits, so whatever
    # the code under test wrote rolls back when the connection closes.
    outer_transaction = await connection.begin()
    test_session: AsyncSession = AsyncSession(
        bind=connection, join_transaction_mode='create_savepoint', expire_on_commit=False
    )
    with bind_factory_session(test_session):
        yield test_session
    await test_session.close()
    await outer_transaction.rollback()


@pytest.fixture(scope='session')
def test_session_factory() -> async_sessionmaker[AsyncSession]:
    # No rollback: whatever a caller commits persists for the rest of the
    # session. Read-only paths only.
    return async_sessionmaker(_contract_test_engine, expire_on_commit=False)


@pytest.fixture(scope='session')
def real_session_factory() -> async_sessionmaker[AsyncSession]:
    """Sessions bound directly to the test engine, with real commits.

    For concurrency tests that need independent connections; the test owns
    cleaning up whatever it writes.
    """
    return async_sessionmaker(_test_engine, expire_on_commit=False)


@pytest.fixture(scope='session')
def app() -> FastAPI:
    from app.main import app as fastapi_app

    return fastapi_app


@pytest_asyncio.fixture
async def client(app: FastAPI, session: AsyncSession) -> AsyncGenerator[AsyncClient]:
    async def _override_get_session() -> AsyncGenerator[AsyncSession]:
        # Mirrors the real provider's rollback: a double that always commits
        # would let a handler that raised still persist its partial writes.
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        else:
            await session.commit()

    async def _ping_test_database() -> None:
        await session.execute(text('SELECT 1'))

    def _override_get_dependency_probes() -> dict[str, Probe]:
        return {'database': _ping_test_database}

    # Both stand in for what the lifespan provides, which the ASGI transport never runs.
    app.dependency_overrides[get_session] = _override_get_session
    app.dependency_overrides[get_dependency_probes] = _override_get_dependency_probes
{%- if cookiecutter.use_multi_tenant == 'yes' %}
    # The tenant gate routes on `Host`, so the client sends the test tenant's.
    base_url: str = f'http://{settings.TENANTS[0].host}'
{%- else %}
    base_url: str = 'http://test'
{%- endif %}
    async with AsyncClient(transport=ASGITransport(app=app), base_url=base_url) as async_client:
        yield async_client
    del app.dependency_overrides[get_session]
    del app.dependency_overrides[get_dependency_probes]
{%- if cookiecutter.use_multi_tenant == 'yes' %}


def _tenant_routed_session_override(engines: TenantTestEngines) -> Callable[..., AsyncGenerator[AsyncSession]]:
    """Build a `get_session` override that picks its engine by the resolved tenant.

    Real commits, not a SAVEPOINT: a cross-tenant isolation test needs a row that
    persists, so another tenant's database can be checked for its absence.
    """

    async def _override_get_session(
        tenant: TenantContext = Depends(resolve_tenant),
    ) -> AsyncGenerator[AsyncSession]:
        async with build_session_factory(engines.engine_for(tenant.db_name))() as request_session:
            try:
                yield request_session
            except Exception:
                await request_session.rollback()
                raise
            else:
                await request_session.commit()

    return _override_get_session


@pytest_asyncio.fixture
async def second_tenant_client(app: FastAPI, tenant_test_engines: TenantTestEngines) -> AsyncGenerator[AsyncClient]:
    """A client whose requests resolve to the second configured tenant's own database."""
    if len(settings.TENANTS) < 2:
        pytest.skip('needs a second tenant in TENANTS')
    app.dependency_overrides[get_session] = _tenant_routed_session_override(tenant_test_engines)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url=f'http://{settings.TENANTS[1].host}'
    ) as async_client:
        yield async_client
    del app.dependency_overrides[get_session]
{%- endif %}


@pytest.fixture
def faker() -> Faker:
    return Faker()


@pytest.fixture
def app_logs(caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> Iterator[pytest.LogCaptureFixture]:
    """Capture the records of the `app` package's loggers, which never reach the root logger."""
    package_logger: logging.Logger = logging.getLogger('app')
    monkeypatch.setattr(package_logger, 'propagate', False)
    package_logger.addHandler(caplog.handler)
    try:
        yield caplog
    finally:
        package_logger.removeHandler(caplog.handler)
