"""Property-based OpenAPI contract tests, run in-process over ASGI."""

import tomllib
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
import schemathesis
from fastapi import FastAPI
from hypothesis import HealthCheck, settings
from schemathesis import Case
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

{% if cookiecutter.use_multi_tenant == 'yes' -%}
from app.core.config import settings as app_settings
{% endif -%}
from app.core.database.session import get_session
from app.core.readiness import Probe, get_dependency_probes
from app.factory import create_app

# Shared with the CLI sweep, so both runners judge the API by the same rules.
_SHARED_CONFIG = tomllib.loads((Path(__file__).resolve().parents[2] / 'schemathesis.toml').read_text(encoding='utf-8'))
_CONFIG = schemathesis.Config.from_dict(
    _SHARED_CONFIG | {'generation': _SHARED_CONFIG.get('generation', {}) | {'max-examples': 30}}
)


@asynccontextmanager
async def _stateless_lifespan(_app: FastAPI) -> AsyncGenerator[None]:
    yield


@pytest.fixture(scope='session')
def contract_app(test_session_factory: async_sessionmaker[AsyncSession]) -> FastAPI:
    """An app of its own, with sessions on the disposable test database.

    Session-scoped because hypothesis reuses a fixture across examples, and the
    factory never rolls back: safe only while fuzzed operations stay read-only.
    """

    async def _override_get_session() -> AsyncIterator[AsyncSession]:
        async with test_session_factory() as contract_session:
            yield contract_session

    contract_app_instance: FastAPI = create_app()
    # Schemathesis' ASGI transport carries no lifespan state; session and probes are overridden.
    contract_app_instance.router.lifespan_context = _stateless_lifespan

    async def _ping_test_database() -> None:
        async with test_session_factory() as probe_session:
            await probe_session.execute(text('SELECT 1'))

    def _override_get_dependency_probes() -> dict[str, Probe]:
        return {'database': _ping_test_database}

    contract_app_instance.dependency_overrides[get_session] = _override_get_session
    contract_app_instance.dependency_overrides[get_dependency_probes] = _override_get_dependency_probes
    return contract_app_instance


@pytest.fixture(scope='session')
def contract_schema(contract_app: FastAPI) -> schemathesis.BaseSchema:
    return schemathesis.openapi.from_asgi('/openapi.json', contract_app, config=_CONFIG)


schema = schemathesis.pytest.from_fixture('contract_schema')


@pytest.mark.contract
@schema.parametrize()
@settings(deadline=None, suppress_health_check=[HealthCheck.too_slow])
def test_every_documented_operation_conforms_to_the_contract(case: Case) -> None:
{%- if cookiecutter.use_multi_tenant == 'yes' %}
    case.call_and_validate(headers={'Host': app_settings.TENANTS[0].host})
{%- else %}
    case.call_and_validate()
{%- endif %}
