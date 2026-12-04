import asyncio
import logging

import pytest

from app.modules.health.exceptions import DependenciesUnavailableError
from app.modules.health.service import HealthService


async def _answers() -> None:
    return None


async def _refuses() -> None:
    raise ConnectionRefusedError


async def _hangs() -> None:
    await asyncio.sleep(10)


async def _hangs_through_cancellation() -> None:
    try:
        await asyncio.sleep(10)
    except asyncio.CancelledError:
        # Like a connection to a hung server, whose cleanup waits on that same server.
        await asyncio.sleep(10)
        raise


@pytest.mark.asyncio
async def test_check_readiness_passes_when_every_probe_answers() -> None:
    service: HealthService = HealthService(probes={'database': _answers, 'redis': _answers}, timeout=1)

    await service.check_readiness()


@pytest.mark.asyncio
async def test_check_readiness_names_every_failing_and_timed_out_probe() -> None:
    service: HealthService = HealthService(
        probes={'database': _refuses, 'redis': _hangs, 'other': _answers}, timeout=0.05
    )

    with pytest.raises(DependenciesUnavailableError) as raised:
        await service.check_readiness()

    assert raised.value.unavailable == ['database', 'redis']


@pytest.mark.asyncio
async def test_check_readiness_logs_each_failure_as_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    service: HealthService = HealthService(probes={'database': _refuses}, timeout=1)

    with (
        caplog.at_level(logging.WARNING, logger='app.modules.health.service'),
        pytest.raises(DependenciesUnavailableError),
    ):
        await service.check_readiness()

    assert [
        (record.levelno, record.getMessage(), record.__dict__['probe'], record.__dict__['error'])
        for record in caplog.records
    ] == [(logging.WARNING, 'Readiness probe failed', 'database', 'ConnectionRefusedError')]


@pytest.mark.asyncio
async def test_check_readiness_answers_on_time_when_a_probe_blocks_its_own_cancellation() -> None:
    service: HealthService = HealthService(probes={'database': _hangs_through_cancellation}, timeout=0.05)

    async with asyncio.timeout(1):
        with pytest.raises(DependenciesUnavailableError) as raised:
            await service.check_readiness()

    assert raised.value.unavailable == ['database']
