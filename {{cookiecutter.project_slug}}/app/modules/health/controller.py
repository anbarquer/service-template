from typing import override

from fastapi import Depends

from app.core.config import settings
from app.core.readiness import Probe, get_dependency_probes
from app.modules.health.generated.controller_base import AbstractHealthController
from app.modules.health.schemas import HealthcheckRead, ReadinessRead
from app.modules.health.service import HealthService

# Below the orchestrator's probe timeout, so a slow dependency reads as a 503, not a hang.
_PROBE_TIMEOUT_SECONDS = 2.0


class HealthController(AbstractHealthController):
    def __init__(
        self,
        *,
        service: HealthService,
        service_name: str,
    ) -> None:
        self._service = service
        self._service_name = service_name

    @override
    async def healthcheck(self) -> HealthcheckRead:
        return HealthcheckRead(
            status='healthy',
            service=self._service_name,
        )

    @override
    async def readiness(self) -> ReadinessRead:
        await self._service.check_readiness()
        return ReadinessRead(
            status='ready',
            service=self._service_name,
        )


async def get_controller(probes: dict[str, Probe] = Depends(get_dependency_probes)) -> AbstractHealthController:
    return HealthController(
        service=HealthService(probes=probes, timeout=_PROBE_TIMEOUT_SECONDS),
        service_name=settings.PROJECT_NAME,
    )
