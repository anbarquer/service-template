from typing import TypedDict

from sqlalchemy.ext.asyncio import AsyncEngine


class AppState(TypedDict):
    """Lifespan-owned state, published to every request via `request.state`."""
{% if cookiecutter.use_multi_tenant == 'yes' %}
    # One engine per tenant database, keyed by `db_name`.
    tenant_engines: dict[str, AsyncEngine]
{%- else %}
    engine: AsyncEngine
{%- endif %}
