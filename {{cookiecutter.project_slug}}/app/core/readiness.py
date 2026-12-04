"""Probes for every external service the API needs to serve, run by the readiness check."""

from collections.abc import Awaitable, Callable
from functools import partial
from typing import TYPE_CHECKING, cast

from fastapi import Request
{%- if cookiecutter.use_taskiq == 'yes' %}
from redis.asyncio import Redis
{%- endif %}
from sqlalchemy import text
{%- if cookiecutter.use_taskiq == 'yes' %}

from app.worker import broker
{%- endif %}

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

    from app.core.state import AppState

type Probe = Callable[[], Awaitable[None]]


async def ping_database(engine: 'AsyncEngine') -> None:
    """Run a trivial query on a pooled connection of `engine`."""
    async with engine.connect() as connection:
        await connection.execute(text('SELECT 1'))
{%- if cookiecutter.use_taskiq == 'yes' %}


async def ping_broker() -> None:
    """Ping the Redis server the task broker uses, through the broker's own pool."""
    # A client built on an existing pool leaves the pool open when it closes.
    async with Redis(connection_pool=broker.connection_pool) as redis:
        await redis.ping()
{%- endif %}


def get_dependency_probes(request: Request) -> dict[str, Probe]:
    """Name one probe per external service; a new required service adds its probe here."""
    state: AppState = cast('AppState', request.state)
{%- if cookiecutter.use_multi_tenant == 'yes' %}
    probes: dict[str, Probe] = {
        f'database:{db_name}': partial(ping_database, engine) for db_name, engine in state['tenant_engines'].items()
    }
{%- else %}
    probes: dict[str, Probe] = {'database': partial(ping_database, state['engine'])}
{%- endif %}
{%- if cookiecutter.use_taskiq == 'yes' %}
    probes['redis'] = ping_broker
{%- endif %}
    return probes
