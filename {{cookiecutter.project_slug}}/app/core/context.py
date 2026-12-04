from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TenantContext:
    """The tenant a request resolved to, bound once per request."""

    id: int
    codename: str
    db_name: str


_tenant_context: ContextVar[TenantContext | None] = ContextVar('tenant_context', default=None)


def current_tenant_context() -> TenantContext | None:
    return _tenant_context.get()


@contextmanager
def bind_tenant_context(tenant: TenantContext) -> Generator[TenantContext]:
    """Bind `tenant` for the block, restoring the previous value on exit."""
    token = _tenant_context.set(tenant)
    try:
        yield tenant
    finally:
        _tenant_context.reset(token)
