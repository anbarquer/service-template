from collections.abc import Callable, Iterator

import pytest
from fastapi import FastAPI, status
from httpx import AsyncClient

from app.core.config import settings
from app.core.readiness import get_dependency_probes


@pytest.mark.asyncio
async def test_healthcheck_returns_200_with_service_name(client: AsyncClient) -> None:
    response = await client.get('/healthcheck/')

    assert response.status_code == status.HTTP_200_OK
    assert response.json() == {'status': 'healthy', 'service': settings.PROJECT_NAME}


@pytest.fixture
def failing_probe(app: FastAPI, client: AsyncClient) -> Iterator[None]:
    """Replace the client's probes with one dependency that refuses, restoring them after."""

    async def _refuses() -> None:
        raise ConnectionRefusedError

    client_override: Callable[..., object] = app.dependency_overrides[get_dependency_probes]
    app.dependency_overrides[get_dependency_probes] = lambda: {'database': _refuses}
    try:
        yield
    finally:
        app.dependency_overrides[get_dependency_probes] = client_override


@pytest.mark.asyncio
async def test_readiness_returns_200_when_the_database_answers(client: AsyncClient) -> None:
    response = await client.get('/readiness/')

    assert response.status_code == status.HTTP_200_OK
    assert response.json() == {'status': 'ready', 'service': settings.PROJECT_NAME}


@pytest.mark.asyncio
@pytest.mark.usefixtures('failing_probe')
async def test_readiness_returns_503_problem_details_when_a_dependency_fails(client: AsyncClient) -> None:
    response = await client.get('/readiness/')

    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    assert response.headers['content-type'] == 'application/problem+json'
    assert response.json() == {
        'type': 'about:blank',
        'title': 'Service Unavailable',
        'status': 503,
        'detail': 'A dependency the service needs is unavailable',
        'instance': '/readiness/',
    }
