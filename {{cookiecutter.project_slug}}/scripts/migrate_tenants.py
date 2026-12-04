#!/usr/bin/env python3
"""
Apply the Alembic migration chain to every configured tenant database.

There is one migration chain, shared by every tenant: this script iterates `settings.TENANTS`, creates a tenant's physical database first if it
does not exist yet — a migration cannot create the database it connects to — and then
runs `alembic upgrade head` against it with the programmatic API, not a shell-out per
tenant.

`--check-only` runs no migration at all: it reads each tenant's `alembic_version` table
and reports whether it matches the chain's head, so convergence can be audited outside a
deploy window too.

Usage:
    python -m scripts.migrate_tenants
    python -m scripts.migrate_tenants --check-only
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote_plus

import anyio.to_thread
import asyncpg
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from app.core.config import Settings, settings
from app.core.database.session import tenant_database_url
from app.core.tenancy import TenantSettings
from migrations import MIGRATION_LOCK_KEY
from scripts import Cell, GREEN, RED, info, table

_ALEMBIC_INI = Path(__file__).resolve().parents[1] / 'alembic.ini'
_MAINTENANCE_DATABASE = 'postgres'


def _credentials(*, settings: Settings) -> str:
    username = quote_plus(settings.DB_USERNAME)
    password = quote_plus(settings.DB_PASSWORD.get_secret_value())
    return f'{username}:{password}@{settings.DB_HOST}:{settings.DB_PORT}'


def _maintenance_dsn(*, settings: Settings) -> str:
    return _plain_dsn(settings=settings, db_name=_MAINTENANCE_DATABASE)


def _plain_dsn(*, settings: Settings, db_name: str) -> str:
    dsn: str = f'postgresql://{_credentials(settings=settings)}/{db_name}'
    return f'{dsn}?sslmode={settings.DB_SSL}' if settings.DB_SSL else dsn


def _upgrade_to_head(url: str) -> None:
    config = Config(str(_ALEMBIC_INI))
    # ConfigParser interpolates `%`, which an escaped password contains.
    config.set_main_option('sqlalchemy.url', url.replace('%', '%%'))
    command.upgrade(config, 'head')


def alembic_head_revision() -> str | None:
    """The revision the migration chain currently ends at, or None when there are none."""
    return ScriptDirectory.from_config(Config(str(_ALEMBIC_INI))).get_current_head()


async def _stamped_revision(*, settings: Settings, db_name: str) -> tuple[bool, str | None]:
    """Whether `db_name` exists, and the revision it is stamped at (`None` if unmigrated)."""
    try:
        connection = await asyncpg.connect(_plain_dsn(settings=settings, db_name=db_name))
    except asyncpg.InvalidCatalogNameError:
        return False, None
    try:
        return True, await connection.fetchval('SELECT version_num FROM alembic_version LIMIT 1')
    except asyncpg.UndefinedTableError:
        return True, None
    finally:
        await connection.close()


async def migrate_tenant(*, settings: Settings, tenant: TenantSettings) -> None:
    """Create `tenant`'s database if it is missing, then bring it to the chain's head."""
    connection = await asyncpg.connect(_maintenance_dsn(settings=settings))
    try:
        # CREATE DATABASE cannot run in a transaction, so this session lock
        # (freed on close) serializes the existence check and the creation.
        await connection.execute('SELECT pg_advisory_lock($1)', MIGRATION_LOCK_KEY)
        if not await connection.fetchval('SELECT 1 FROM pg_database WHERE datname = $1', tenant.db_name):
            await connection.execute(f'CREATE DATABASE "{tenant.db_name}"')
    finally:
        await connection.close()
    await anyio.to_thread.run_sync(_upgrade_to_head, tenant_database_url(tenant.db_name))


async def migrate_all_tenants(*, settings: Settings, tenants: Sequence[TenantSettings]) -> None:
    for tenant in tenants:
        await migrate_tenant(settings=settings, tenant=tenant)


@dataclass(frozen=True)
class TenantMigrationStatus:
    """One tenant's applied Alembic revision, checked against the chain's head."""

    tenant: TenantSettings
    exists: bool
    revision: str | None

    @property
    def is_current(self) -> bool:
        # A missing database is behind even when the chain is still empty.
        return self.exists and self.revision == alembic_head_revision()


@dataclass(frozen=True)
class ConvergenceReport:
    """Whether every configured tenant is stamped at the migration chain's head."""

    statuses: tuple[TenantMigrationStatus, ...]

    @property
    def all_converged(self) -> bool:
        return all(status.is_current for status in self.statuses)

    @property
    def behind(self) -> tuple[TenantMigrationStatus, ...]:
        return tuple(status for status in self.statuses if not status.is_current)


async def check_convergence(*, settings: Settings, tenants: Sequence[TenantSettings]) -> ConvergenceReport:
    statuses: list[TenantMigrationStatus] = []
    for tenant in tenants:
        exists, revision = await _stamped_revision(settings=settings, db_name=tenant.db_name)
        statuses.append(TenantMigrationStatus(tenant=tenant, exists=exists, revision=revision))
    return ConvergenceReport(statuses=tuple(statuses))


def _status_cell(status: TenantMigrationStatus) -> Cell:
    if not status.exists:
        return ('MISSING', RED)
    return ('UP TO DATE', GREEN) if status.is_current else ('OUTDATED', RED)


async def _run(*, check_only: bool) -> int:
    if check_only:
        report = await check_convergence(settings=settings, tenants=settings.TENANTS)
        rows = [
            [(f'{status.tenant.codename} ({status.tenant.db_name})', ''), _status_cell(status)]
            for status in report.statuses
        ]
        for row in table(('Tenant', 'Status'), rows):
            print(row)
        return 0 if report.all_converged else 1

    for tenant in settings.TENANTS:
        info(f'Migrating {tenant.codename} ({tenant.db_name})...')
        await migrate_tenant(settings=settings, tenant=tenant)
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description='Apply the Alembic chain to every configured tenant database.')
    parser.add_argument(
        '--check-only', action='store_true', help="report convergence against the chain's head without migrating"
    )
    args = parser.parse_args()
    sys.exit(asyncio.run(_run(check_only=args.check_only)))


if __name__ == '__main__':
    main()
