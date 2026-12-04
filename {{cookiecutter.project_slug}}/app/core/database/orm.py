from datetime import datetime
from typing import Any, ClassVar, Self, override

from sqlalchemy import BigInteger, ColumnElement, DateTime, MetaData, event, func, inspect
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import (
    DeclarativeBase,
    InstanceState,
    Mapped,
    ORMExecuteState,
    Session,
    mapped_column,
    with_loader_criteria,
)

from app.core.clock import utc_now

NAMING_CONVENTION: dict[str, str] = {
    'ix': 'ix_%(column_0_label)s',
    'uq': 'uq_%(table_name)s_%(column_0_name)s',
    'ck': 'ck_%(table_name)s_%(column_0_name)s',
    'fk': 'fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s',
    'pk': 'pk_%(table_name)s',
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    # Every bare `Mapped[int]` resolves to a 64-bit column, `BaseWithId.id` included,
    # so a FK column can never end up narrower than the PK it targets.
    type_annotation_map: ClassVar[dict[type, Any]] = {int: BigInteger}

    # Subclasses list the columns that tell two of their rows apart in a log.
    __repr_attrs__: ClassVar[tuple[str, ...]] = ()
    __repr_max_length__: ClassVar[int] = 15

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=utc_now, nullable=False
    )

    @classmethod
    def _get_pk_field(cls):  # noqa: ANN206
        mapper = inspect(cls)
        fields = mapper.primary_key

        if len(fields) != 1:
            raise ValueError(f'{cls.__name__} has composite primary key')

        return fields[0]

    @hybrid_property
    def pk(self) -> object:
        """The value of this row's single-column primary key."""
        pk_field = type(self)._get_pk_field()
        if pk_field.key is None:
            raise ValueError(f'{type(self).__name__} primary key column has no key')
        return getattr(self, pk_field.key)

    # A distinct name keeps the instance/expression pair from shadowing one
    # name, which a type checker reads as a redeclaration.
    @pk.inplace.expression
    @classmethod
    def _pk_expression(cls) -> ColumnElement[Any]:
        return cls._get_pk_field()

    def __repr__(self) -> str:
        state: InstanceState[Self] = inspect(self)

        def _value_of(key: str) -> str:
            if not hasattr(type(self), key):
                return '<unknown>'
            # Reading an expired or deferred attribute emits a query, which under
            # asyncio raises MissingGreenlet.
            if key in state.unloaded:
                return '<unloaded>'
            value: object = getattr(self, key)
            if not isinstance(value, str):
                return str(value)
            # Only text is truncated: half a UUID identifies less than the whole one,
            # and half a nested repr loses its bracket.
            if len(value) > self.__repr_max_length__:
                return f"'{value[: self.__repr_max_length__]}...'"
            return f"'{value}'"

        labelled: bool = len(self.__repr_attrs__) > 1
        attrs: str = ' '.join(f'{key}:{_value_of(key)}' if labelled else _value_of(key) for key in self.__repr_attrs__)
        # Only a persistent row has an identity: `#None` means unflushed.
        identity: str = '-'.join(str(value) for value in state.identity) if state.identity else 'None'
        name: str = type(self).__name__
        return f'<{name} #{identity} {attrs}>' if attrs else f'<{name} #{identity}>'


class BaseWithId(Base):
    __abstract__ = True

    id: Mapped[int] = mapped_column(primary_key=True)


class SoftDeleteMixin:
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None

    def soft_delete(self) -> None:
        self.deleted_at = utc_now()


@event.listens_for(Session, 'do_orm_execute')
def _exclude_soft_deleted(execute_state: ORMExecuteState) -> None:
    if (
        execute_state.is_select
        and not execute_state.is_column_load
        and not execute_state.is_relationship_load
        and not execute_state.execution_options.get('include_deleted', False)
    ):
        execute_state.statement = execute_state.statement.options(
            with_loader_criteria(SoftDeleteMixin, lambda cls: cls.deleted_at.is_(None), include_aliases=True)
        )


# Referencing the listeners is what keeps them from reading as dead code:
# SQLAlchemy calls them at runtime, which no static analysis can observe.
_ORM_LISTENERS = (_exclude_soft_deleted,)


class ConnectionInTransactionError(Exception):
    """A session was opened over a connection that already has a transaction in progress."""


class _ConnectionSessionMaker(async_sessionmaker[AsyncSession]):
    def __init__(self, *, connection: AsyncConnection) -> None:
        super().__init__(connection, expire_on_commit=False)
        self._connection: AsyncConnection = connection

    @override
    def __call__(self, **local_kw: object) -> AsyncSession:
        # Over a busy connection a session's commit would silently not commit.
        if self._connection.in_transaction():
            raise ConnectionInTransactionError('The connection already has a transaction in progress.')
        return super().__call__(**local_kw)


def build_session_factory(bind: AsyncEngine | AsyncConnection) -> async_sessionmaker[AsyncSession]:
    """Build a session factory over an engine's pool or over one checked-out connection.

    Over a connection, each transaction a session begins commits or rolls back on its
    own and leaves the connection open. Opening a session raises
    `ConnectionInTransactionError` while the connection has a transaction in progress.
    The connection is used by one session at a time and closed by whoever took it.
    """
    if isinstance(bind, AsyncConnection):
        return _ConnectionSessionMaker(connection=bind)
    return async_sessionmaker(bind, expire_on_commit=False)
