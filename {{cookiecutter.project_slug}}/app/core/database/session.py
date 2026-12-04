from collections.abc import AsyncGenerator
from typing import TYPE_CHECKING, cast

from fastapi import {% if cookiecutter.use_multi_tenant == 'yes' %}Depends, {% endif %}Request
from sqlalchemy import event
from sqlalchemy.engine import ExceptionContext
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from app.core.config import settings
{%- if cookiecutter.use_multi_tenant == 'yes' %}
from app.core.context import TenantContext
{%- endif %}
from app.core.database.orm import build_session_factory
{%- if cookiecutter.use_multi_tenant == 'yes' %}
from app.core.tenancy import resolve_tenant
{%- endif %}

if TYPE_CHECKING:
    from app.core.state import AppState

_SCHEMA_NAME_FIELDS: tuple[str, ...] = ('table_name', 'column_name', 'constraint_name')


def describe_database_error(orig: BaseException | None) -> str:
    """Name a driver error by its SQLSTATE and the schema objects it involves, never by the values."""
    details: list[str] = [f'sqlstate={getattr(orig, "sqlstate", None)}']
    details.extend(f'{field}={value}' for field in _SCHEMA_NAME_FIELDS if (value := getattr(orig, field, None)))
    return ', '.join(details)


def _redact_database_error(context: ExceptionContext) -> None:
    error: BaseException | None = context.sqlalchemy_exception
    if not isinstance(error, DBAPIError) or error.orig is None:
        return
    orig: BaseException = error.orig
    for field in _SCHEMA_NAME_FIELDS:
        setattr(orig, field, getattr(orig.__cause__, field, None))
    description: str = f'{type(orig).__name__} ({describe_database_error(orig)})'
    orig.args = (description,)
    orig.__cause__ = None
    orig.__context__ = None
    error.args = (f'({type(orig).__module__}.{type(orig).__name__}) {description}',)


def build_engine(url: str) -> AsyncEngine:
    """Build an engine whose errors never carry row values, for the lifespan to own and dispose."""
    engine: AsyncEngine = create_async_engine(
        url,
        echo=False,
        hide_parameters=True,
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_MAX_OVERFLOW,
        pool_timeout=settings.DB_POOL_TIMEOUT,
        pool_pre_ping=True,
    )
    event.listen(engine.sync_engine, 'handle_error', _redact_database_error)
    return engine
{%- if cookiecutter.use_multi_tenant == 'yes' %}


def tenant_database_url(db_name: str) -> str:
    """The SQLAlchemy URL for a tenant's database, given its `db_name`."""
    return settings.database_url_for(db_name=db_name)


async def get_session(
    request: Request, tenant: TenantContext = Depends(resolve_tenant)
) -> AsyncGenerator[AsyncSession, None]:
    """One request, one transaction against the resolved tenant's database.

    Commits on return and rolls back on exception. Depend on it with
    `Depends(get_session, scope='function')`: at the default `request` scope the
    commit runs after the response has been sent.
    """
    state: AppState = cast('AppState', request.state)
    async with build_session_factory(state['tenant_engines'][tenant.db_name])() as session:
{%- else %}


async def get_session(request: Request) -> AsyncGenerator[AsyncSession, None]:
    """One request, one transaction: commit on return, roll back on exception.

    Depend on it with `Depends(get_session, scope='function')`: at the default
    `request` scope the commit runs after the response has been sent.
    """
    state: AppState = cast('AppState', request.state)
    async with build_session_factory(state['engine'])() as session:
{%- endif %}
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        else:
            await session.commit()
