import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from app.core.config import settings
from app.core.database.orm import Base

# Register every module's model here, one import per module, e.g.:
# from app.modules.invoices import model as invoices_model
from migrations import MIGRATION_LOCK_KEY, include_object

config = context.config

if config.config_file_name is not None:
    # Run in-process, the default would disable every logger already created.
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata

_CONFIGURE_OPTIONS: dict[str, object] = {
    'target_metadata': target_metadata,
    'compare_type': True,
    'compare_server_default': True,
    'include_object': include_object,
    # Every module owns a schema, so autogenerate has to look past `public`.
    'include_schemas': True,
    'version_table_schema': 'public',
}


def database_url() -> str:
    """The URL to migrate: an explicit override when the caller set one, else the app's.

    The tenant runner sets `sqlalchemy.url` to aim the chain at each tenant's database.
    """
    return config.get_main_option('sqlalchemy.url') or settings.database_url


def run_migrations_offline() -> None:
    context.configure(url=database_url(), literal_binds=True, dialect_opts={'paramstyle': 'named'}, **_CONFIGURE_OPTIONS)
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, **_CONFIGURE_OPTIONS)
    with context.begin_transaction():
        # A concurrent run waits here, then finds the chain already at head.
        connection.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': MIGRATION_LOCK_KEY})
        context.run_migrations()


async def run_async_migrations() -> None:
    configuration = config.get_section(config.config_ini_section, {})
    configuration['sqlalchemy.url'] = database_url()
    connectable = async_engine_from_config(configuration, prefix='sqlalchemy.', poolclass=pool.NullPool)
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_async_migrations())
