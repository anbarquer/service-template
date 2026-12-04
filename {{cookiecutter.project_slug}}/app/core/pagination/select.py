"""Async pagination for every repository that pages over a real SQL table.

The single entry point: it owns the page context, so no caller opens `set_page` itself.
"""

from collections.abc import Awaitable, Callable, Sequence
from typing import Any, TypedDict, Unpack, overload

from fastapi_pagination import set_page
from fastapi_pagination.bases import AbstractPage
from fastapi_pagination.config import Config
from fastapi_pagination.ext.sqlalchemy import Selectable, UnwrapMode, apaginate
from fastapi_pagination.types import AdditionalData
from sqlalchemy import ColumnElement, Row, Select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.pagination.page import PageParams

type _Transformer[ItemT] = Callable[[Sequence[ItemT]], Sequence[Any] | Awaitable[Sequence[Any]]]


class PaginateOptions(TypedDict, total=False):
    """What `paginate_select` forwards to the underlying paginator untouched, with its defaults."""

    # Quoted: the library declares `Selectable` as a string alias, so
    # subscripting it at runtime raises. Only the type checker resolves it.
    count_query: 'Selectable[*tuple[Any, ...]] | None'
    inline_count: ColumnElement[int] | None
    subquery_count: bool
    unwrap_mode: UnwrapMode | None
    additional_data: AdditionalData | None
    unique: bool
    config: Config | None


@overload
async def paginate_select[EntityT, PageT: AbstractPage[Any]](
    session: AsyncSession,
    statement: Select[tuple[EntityT]],
    *,
    page: int,
    size: int,
    into: type[PageT],
    transformer: _Transformer[EntityT],
    **options: Unpack[PaginateOptions],
) -> PageT: ...


@overload
async def paginate_select[*ColumnsT, PageT: AbstractPage[Any]](
    session: AsyncSession,
    statement: Select[tuple[*ColumnsT]],
    *,
    page: int,
    size: int,
    into: type[PageT],
    transformer: _Transformer[Row[tuple[*ColumnsT]]],
    **options: Unpack[PaginateOptions],
) -> PageT: ...


async def paginate_select[PageT: AbstractPage[Any]](  # noqa: PLR0913 -- the window, the page
    # class and the transformer are what every caller decides
    session: AsyncSession,
    statement: Select[tuple[Any, ...]],
    *,
    page: int,
    size: int,
    into: type[PageT],
    transformer: _Transformer[Any],
    **options: Unpack[PaginateOptions],
) -> PageT:
    """Page `statement` in SQL and build `into` from the rows `transformer` returns.

    `LIMIT`/`OFFSET` and the count run in the database, so every criterion that decides
    which rows and in what order has to be part of `statement`. A `select(Model)` hands
    the transformer entities; a select of several columns hands it rows.

    Args:
        into: the page class the response publishes; also what fixes the item type, which
            is why the transformer's own output is not narrowed here.
        transformer: builds the page's items from the loaded rows, in one pass. May be
            async: a page whose items need something the statement cannot reach — a
            resolution through another domain's seam — awaits it here, for the rows of
            that page only.
        options: forwarded to the underlying paginator, keeping its own semantics and
            defaults; `count_query` replaces the default count — a subquery over
            `statement` — when counting the filtered set is more expensive than the page.
    """
    # `set_page` lives here and not at the call site: it is a context variable the
    # library reads while paginating, and forgetting it pages into the default envelope.
    with set_page(into):
        paged: PageT = await apaginate(
            session,
            statement,
            params=PageParams(page=page, size=size),
            transformer=transformer,
            **options,
        )
    return paged
