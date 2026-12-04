import pytest
from sqlalchemy.ext.asyncio import AsyncConnection
from starlette.requests import Request

from app.core.readiness import Probe, get_dependency_probes


@pytest.mark.asyncio
async def test_dependency_probes_cover_every_external_service_and_reach_the_database(
    connection: AsyncConnection,
) -> None:
{%- if cookiecutter.use_multi_tenant == 'yes' %}
    state: dict[str, object] = {'tenant_engines': {'tenant_a': connection.engine, 'tenant_b': connection.engine}}
    database_probes: list[str] = ['database:tenant_a', 'database:tenant_b']
{%- else %}
    state: dict[str, object] = {'engine': connection.engine}
    database_probes: list[str] = ['database']
{%- endif %}

    probes: dict[str, Probe] = get_dependency_probes(Request({'type': 'http', 'state': state}))

    assert sorted(probes) == [*database_probes{% if cookiecutter.use_taskiq == 'yes' %}, 'redis'{% endif %}]
    for name in database_probes:
        await probes[name]()
