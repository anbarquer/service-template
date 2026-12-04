import pytest
from fastapi import APIRouter, Depends, FastAPI, status
from httpx import ASGITransport, AsyncClient

from app.core.config import settings
from app.core.tenancy import resolve_tenant
from app.factory import create_app

_ENDPOINT = '/gated/'
_UNKNOWN_HOST = 'unknown.example.com'


@pytest.fixture(scope='module')
def gated_app() -> FastAPI:
    # Every shipped route skips the gate, so a gated one is mounted here.
    router: APIRouter = APIRouter(dependencies=[Depends(resolve_tenant)])

    @router.get(_ENDPOINT)
    async def gated() -> dict[str, str]:
        return {'status': 'ok'}

    fastapi_app: FastAPI = create_app()
    fastapi_app.include_router(router)
    return fastapi_app


@pytest.mark.asyncio
async def test_an_unknown_host_is_refused_with_421_problem_details(gated_app: FastAPI) -> None:
    async with AsyncClient(transport=ASGITransport(app=gated_app), base_url=f'http://{_UNKNOWN_HOST}') as client:
        response = await client.get(_ENDPOINT)

    assert response.status_code == status.HTTP_421_MISDIRECTED_REQUEST
    assert response.headers['content-type'].startswith('application/problem+json')
    body = response.json()
    assert body['title'] == 'Misdirected Request'
    assert _UNKNOWN_HOST in body['detail']
    assert body['instance'] == _ENDPOINT


@pytest.mark.asyncio
async def test_a_configured_tenant_host_passes_the_gate(gated_app: FastAPI) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=gated_app), base_url=f'http://{settings.TENANTS[0].host}'
    ) as client:
        response = await client.get(_ENDPOINT)

    assert response.status_code == status.HTTP_200_OK
