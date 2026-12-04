import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping

from app.modules.health.exceptions import DependenciesUnavailableError

logger = logging.getLogger(__name__)

type Probe = Callable[[], Awaitable[None]]


def _retrieve_outcome(task: asyncio.Future[None]) -> None:
    # Marks a late failure as seen, so asyncio does not log it as never retrieved.
    if not task.cancelled():
        task.exception()


class HealthService:
    def __init__(self, *, probes: Mapping[str, Probe], timeout: float) -> None:
        self._probes = probes
        self._timeout = timeout

    async def check_readiness(self) -> None:
        """Run every probe concurrently, and raise if any of them fails or outlasts the timeout."""
        tasks: dict[str, asyncio.Future[None]] = {
            name: asyncio.ensure_future(probe()) for name, probe in self._probes.items()
        }
        if not tasks:
            return
        await asyncio.wait(tasks.values(), timeout=self._timeout)
        unavailable: list[str] = []
        for name, task in tasks.items():
            if not task.done():
                # Not awaited: a hung server can block the probe's own cleanup indefinitely.
                task.cancel()
                task.add_done_callback(_retrieve_outcome)
                logger.warning('Readiness probe failed', extra={'probe': name, 'error': 'TimeoutError'})
                unavailable.append(name)
            elif (error := task.exception()) is not None:
                logger.warning('Readiness probe failed', extra={'probe': name, 'error': type(error).__name__})
                unavailable.append(name)
        if unavailable:
            raise DependenciesUnavailableError(unavailable=unavailable)
