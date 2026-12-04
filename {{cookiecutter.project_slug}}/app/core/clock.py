from collections.abc import Callable
from datetime import UTC, datetime

type Clock = Callable[[], datetime]


def utc_now() -> datetime:
    """The current instant, always timezone-aware."""
    return datetime.now(UTC)


async def get_clock() -> Clock:
    """Hand out a clock pinned to the instant the request resolved it.

    Everything below the HTTP layer reads `now` through this, so two checks in the
    same request cannot straddle a tick and disagree about which rows are current.
    """
    pinned: datetime = utc_now()
    return lambda: pinned
