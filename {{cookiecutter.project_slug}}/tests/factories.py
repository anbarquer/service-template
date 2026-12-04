from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, ClassVar

from polyfactory.factories.sqlalchemy_factory import SQLAlchemyFactory, SQLAlchemyPersistenceMethod
from polyfactory.fields import Ignore
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass
class _BoundSession:
    session: AsyncSession | None = None


_bound = _BoundSession()


def current_factory_session() -> AsyncSession:
    """The session bound to the running test."""
    if _bound.session is None:
        raise RuntimeError('No session is bound: the test has to request the `session` fixture.')
    return _bound.session


@contextmanager
def bind_factory_session(session: AsyncSession) -> Generator[AsyncSession]:
    """Bind `session` for the block, restoring the previous value on exit."""
    previous = _bound.session
    _bound.session = session
    try:
        yield session
    finally:
        _bound.session = previous


class BaseSQLAlchemyFactory[ModelT](SQLAlchemyFactory[ModelT]):
    __is_base_factory__ = True
    # Resolved when a row is persisted, not when the class is declared, so nothing
    # binds a session by hand; unbound raises rather than reusing a closed one.
    __async_session__ = staticmethod(current_factory_session)
    __set_primary_key__: ClassVar[bool] = False
    __set_foreign_keys__: ClassVar[bool] = False
    __set_relationships__: ClassVar[bool] = False
    __set_association_proxy__: ClassVar[bool] = False
    __allow_none_optionals__: ClassVar[bool] = False
    __use_defaults__: ClassVar[bool] = True
    __persistence_method__: ClassVar[SQLAlchemyPersistenceMethod] = SQLAlchemyPersistenceMethod.FLUSH

    # `__allow_none_optionals__ = False` would otherwise stamp every fresh row as
    # already soft-deleted, since `SoftDeleteMixin.deleted_at` is `Optional`.
    deleted_at = None

    # Left unset so the engine's `now()` default stamps them; generated values are random dates.
    created_at = Ignore()
    updated_at = Ignore()

    @classmethod
    def get_provider_map(cls) -> dict[Any, Callable[[], Any]]:
        # Every `datetime` column in this project is `TIMESTAMP(timezone=True)`.
        return {**super().get_provider_map(), datetime: lambda: cls.__faker__.date_time_between(tzinfo=UTC)}
