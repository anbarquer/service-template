"""The page envelope every paginated response extends, and the paging parameters it validates."""

from fastapi import Query
from fastapi_pagination import Page as LibraryPage
from fastapi_pagination import Params


class PageParams(Params):
    """`page` and `size` with the bounds and defaults `openapi.yaml` gives every paginated operation."""

    # Hidden: `add_pagination` declares these on every page route besides the
    # generated router's own, which are the ones the published contract shows.
    page: int = Query(1, ge=1, le=1_000_000, include_in_schema=False)
    size: int = Query(20, ge=1, le=100, include_in_schema=False)


class Page[ItemT](LibraryPage[ItemT]):
    """The `{items, total, page, size, pages}` envelope, paged with `PageParams`."""

    __params_type__ = PageParams
