from unittest.mock import AsyncMock, create_autospec

import pytest

from app.modules.health.controller import HealthController
from app.modules.health.exceptions import DependenciesUnavailableError
from app.modules.health.schemas import HealthcheckRead, ReadinessRead
from app.modules.health.service import HealthService


def _controller(*, service: HealthService) -> HealthController:
    return HealthController(service=service, service_name='{{ cookiecutter.project_slug }}')


@pytest.mark.asyncio
async def test_healthcheck_returns_status_and_service_name() -> None:
    controller: HealthController = _controller(service=create_autospec(HealthService, instance=True))

    response: HealthcheckRead = await controller.healthcheck()

    assert response == HealthcheckRead(status='healthy', service='{{ cookiecutter.project_slug }}')


@pytest.mark.asyncio
async def test_readiness_returns_ready_when_every_dependency_answers() -> None:
    service: HealthService = create_autospec(HealthService, instance=True)
    controller: HealthController = _controller(service=service)

    response: ReadinessRead = await controller.readiness()

    assert response == ReadinessRead(status='ready', service='{{ cookiecutter.project_slug }}')


@pytest.mark.asyncio
async def test_readiness_propagates_unavailable_dependencies() -> None:
    service: HealthService = create_autospec(HealthService, instance=True)
    service.check_readiness = AsyncMock(side_effect=DependenciesUnavailableError(unavailable=['database']))
    controller: HealthController = _controller(service=service)

    with pytest.raises(DependenciesUnavailableError):
        await controller.readiness()
