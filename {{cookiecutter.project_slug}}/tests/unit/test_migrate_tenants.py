import asyncio
import contextlib
from collections.abc import AsyncGenerator

import asyncpg
import pytest
import pytest_asyncio
from alembic.config import Config

from app.core.config import Settings, settings
from app.core.tenancy import TenantSettings
from migrations import MIGRATION_LOCK_KEY
from scripts.migrate_tenants import _maintenance_dsn, _plain_dsn, _upgrade_to_head, check_convergence, migrate_tenant
from tests.database import (
    alembic_head_revision,
    create_disposable_database,
    database_exists,
    drop_disposable_database,
    stamped_revision,
)

_TENANT_A = 'test_migrate_tenant_a'
_TENANT_B = 'test_migrate_tenant_b'


def _tenant(*, db_name: str, tenant_id: int) -> TenantSettings:
    return TenantSettings(id=tenant_id, codename=db_name, name=db_name, host=f'{db_name}.test', db_name=db_name)


@pytest_asyncio.fixture
async def clean_tenant_databases() -> AsyncGenerator[None]:
    for name in (_TENANT_A, _TENANT_B):
        await drop_disposable_database(settings=settings, name=name)
    yield
    for name in (_TENANT_A, _TENANT_B):
        await drop_disposable_database(settings=settings, name=name)


@pytest.mark.asyncio
@pytest.mark.usefixtures('clean_tenant_databases')
async def test_migrate_tenant_creates_the_database_when_missing() -> None:
    await migrate_tenant(settings=settings, tenant=_tenant(db_name=_TENANT_A, tenant_id=101))

    assert await database_exists(settings=settings, name=_TENANT_A)


@pytest.mark.asyncio
@pytest.mark.usefixtures('clean_tenant_databases')
async def test_migrate_tenant_applies_the_full_chain() -> None:
    await migrate_tenant(settings=settings, tenant=_tenant(db_name=_TENANT_A, tenant_id=101))

    assert await stamped_revision(settings=settings, name=_TENANT_A) == alembic_head_revision()


@pytest.mark.asyncio
@pytest.mark.usefixtures('clean_tenant_databases')
async def test_migrate_tenant_waits_while_another_migration_holds_the_lock() -> None:
    await create_disposable_database(settings=settings, name=_TENANT_A)
    holder = await asyncpg.connect(_plain_dsn(settings=settings, db_name=_TENANT_A))
    migration: asyncio.Task[None] | None = None
    try:
        # Stands in for another task's migration of the same tenant database.
        transaction = holder.transaction()
        await transaction.start()
        await holder.execute('SELECT pg_advisory_xact_lock($1)', MIGRATION_LOCK_KEY)

        migration = asyncio.create_task(
            migrate_tenant(settings=settings, tenant=_tenant(db_name=_TENANT_A, tenant_id=101))
        )
        for _ in range(100):
            if await holder.fetchval(
                "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"
                ' AND database = (SELECT oid FROM pg_database WHERE datname = current_database())'
            ):
                break
            await asyncio.sleep(0.1)
        else:
            pytest.fail('The migration never waited on the migration lock')

        assert not migration.done()

        await transaction.commit()
        await migration

        assert await stamped_revision(settings=settings, name=_TENANT_A) == alembic_head_revision()
    finally:
        await holder.close()
        if migration is not None:
            with contextlib.suppress(Exception):
                await migration


@pytest.mark.asyncio
@pytest.mark.usefixtures('clean_tenant_databases')
async def test_migrate_tenant_creates_a_missing_database_once_when_run_concurrently(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _skip_upgrade(url: str) -> None: ...

    monkeypatch.setattr('scripts.migrate_tenants._upgrade_to_head', _skip_upgrade)
    tenant = _tenant(db_name=_TENANT_A, tenant_id=101)

    await asyncio.gather(
        migrate_tenant(settings=settings, tenant=tenant),
        migrate_tenant(settings=settings, tenant=tenant),
    )

    assert await database_exists(settings=settings, name=_TENANT_A)


@pytest.mark.asyncio
@pytest.mark.usefixtures('clean_tenant_databases')
async def test_check_convergence_reports_no_drift_when_every_tenant_is_current() -> None:
    tenant_a = _tenant(db_name=_TENANT_A, tenant_id=101)
    tenant_b = _tenant(db_name=_TENANT_B, tenant_id=102)
    await migrate_tenant(settings=settings, tenant=tenant_a)
    await migrate_tenant(settings=settings, tenant=tenant_b)

    report = await check_convergence(settings=settings, tenants=[tenant_a, tenant_b])

    assert report.all_converged
    assert not report.behind


@pytest.mark.asyncio
@pytest.mark.usefixtures('clean_tenant_databases')
async def test_check_convergence_treats_a_missing_tenant_database_as_behind() -> None:
    tenant_a = _tenant(db_name=_TENANT_A, tenant_id=101)
    tenant_b = _tenant(db_name=_TENANT_B, tenant_id=102)
    await migrate_tenant(settings=settings, tenant=tenant_a)

    report = await check_convergence(settings=settings, tenants=[tenant_a, tenant_b])

    assert not report.all_converged
    assert [status.tenant.codename for status in report.behind] == [tenant_b.codename]


@pytest.mark.asyncio
@pytest.mark.usefixtures('clean_tenant_databases')
@pytest.mark.skipif(alembic_head_revision() is None, reason='an empty chain leaves nothing to fall behind on')
async def test_check_convergence_identifies_the_tenant_left_behind() -> None:
    tenant_a = _tenant(db_name=_TENANT_A, tenant_id=101)
    tenant_b = _tenant(db_name=_TENANT_B, tenant_id=102)
    await migrate_tenant(settings=settings, tenant=tenant_a)
    await create_disposable_database(settings=settings, name=_TENANT_B)

    report = await check_convergence(settings=settings, tenants=[tenant_a, tenant_b])

    assert not report.all_converged
    assert [status.tenant.codename for status in report.behind] == [tenant_b.codename]


def _settings_with_ssl(mode: str) -> Settings:
    return Settings(
        _env_file=None,
        DB_USERNAME='user',
        DB_PASSWORD='secret',  # noqa: S106
        DB_HOST='db.example.com',
        DB_PORT=6543,
        DB_SSL=mode,
    )


def test_direct_dsns_carry_no_sslmode_when_db_ssl_is_empty() -> None:
    ssl_settings: Settings = _settings_with_ssl('')

    assert _maintenance_dsn(settings=ssl_settings) == 'postgresql://user:secret@db.example.com:6543/postgres'
    assert _plain_dsn(settings=ssl_settings, db_name='acme') == 'postgresql://user:secret@db.example.com:6543/acme'


def test_direct_dsns_require_ssl_when_db_ssl_is_require() -> None:
    ssl_settings: Settings = _settings_with_ssl('require')

    assert (
        _maintenance_dsn(settings=ssl_settings)
        == 'postgresql://user:secret@db.example.com:6543/postgres?sslmode=require'
    )
    assert (
        _plain_dsn(settings=ssl_settings, db_name='acme')
        == 'postgresql://user:secret@db.example.com:6543/acme?sslmode=require'
    )


def test_upgrade_to_head_hands_alembic_an_escaped_url_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    urls: list[str | None] = []

    def _fake_upgrade(config: Config, revision: str) -> None:
        urls.append(config.get_main_option('sqlalchemy.url'))

    monkeypatch.setattr('scripts.migrate_tenants.command.upgrade', _fake_upgrade)

    _upgrade_to_head('postgresql+asyncpg://user:p%40ss%25@db.example.com:6543/acme')

    assert urls == ['postgresql+asyncpg://user:p%40ss%25@db.example.com:6543/acme']
