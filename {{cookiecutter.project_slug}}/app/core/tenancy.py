import logging
from collections.abc import AsyncGenerator
from typing import Annotated

from fastapi import HTTPException, Request, status
from pydantic import BaseModel, Field

from app.core.context import TenantContext, bind_tenant_context

logger = logging.getLogger(__name__)

type NonEmptyStr = Annotated[str, Field(min_length=1)]


class TenantSettings(BaseModel):
    """Static identity and database connection for one tenant."""

    id: int
    codename: NonEmptyStr
    name: NonEmptyStr
    # An empty host matches a request without a `Host` header, which would make
    # that tenant the catch-all for every unrouted request.
    host: NonEmptyStr
    db_name: NonEmptyStr


def resolve_tenant_by_host(tenants: list[TenantSettings], host: str) -> TenantSettings | None:
    """Return the tenant whose `host` matches, or `None` if none does."""
    return next((tenant for tenant in tenants if tenant.host == host), None)


async def resolve_tenant(request: Request) -> AsyncGenerator[TenantContext]:
    """Bind and yield the tenant whose host matches this request, or reject it with 421.

    Every generated router depends on this before anything else, so no database
    session is ever opened for a host that resolves to no tenant.
    """
    # Deferred: app.core.config imports TenantSettings from this module.
    from app.core.config import get_settings  # noqa: PLC0415

    host: str = request.headers.get('host', '')
    tenant: TenantSettings | None = resolve_tenant_by_host(tenants=get_settings().TENANTS, host=host)
    if tenant is None:
        logger.warning('Rejecting request for host %r: it resolves to no configured tenant', host)
        raise HTTPException(
            status_code=status.HTTP_421_MISDIRECTED_REQUEST,
            detail=f'No tenant is configured for host {host!r}',
        )

    with bind_tenant_context(TenantContext(id=tenant.id, codename=tenant.codename, db_name=tenant.db_name)) as context:
        yield context
