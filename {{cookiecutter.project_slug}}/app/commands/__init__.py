import asyncio
import logging
from collections.abc import Callable, Coroutine
from datetime import timedelta
from functools import wraps
from timeit import default_timer as timer

logger = logging.getLogger(__name__)


def measure[**P, R](func: Callable[P, R]) -> Callable[P, R]:
    """Log how long the command took, whether it succeeded or not."""

    @wraps(func)
    def _time_it(*args: P.args, **kwargs: P.kwargs) -> R:
        start: float = timer()
        try:
            return func(*args, **kwargs)
        finally:
            logger.info('Command finished', extra={'elapsed': str(timedelta(seconds=timer() - start))})

    return _time_it


def run_async[**P, R](func: Callable[P, Coroutine[object, object, R]]) -> Callable[P, R]:
    """Let Typer, which only calls sync functions, run an async command."""

    @wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        return asyncio.run(func(*args, **kwargs))

    return wrapper
