# Re-exported by name, not via `pytest_plugins`, which collides with pytest's
# auto-discovery; this file is every test's ancestor, so the fixtures resolve.
import asyncio

import pytest

from app.core.config import settings
from tests.conftest import (  # noqa: F401
    app,
    app_logs,
    client,
    connection,
    faker,
    initialize_test_database,
    real_session_factory,
{%- if cookiecutter.use_multi_tenant == 'yes' %}
    second_tenant_client,
{%- endif %}
    session,
{%- if cookiecutter.use_multi_tenant == 'yes' %}
    tenant_test_engines,
{%- endif %}
    test_session_factory,
)
from tests.database import DatabaseUnreachableError, assert_server_reachable


def pytest_addoption(parser: pytest.Parser) -> None:
    """Register `--reuse-db`."""
    # Here and not in tests/conftest.py: pytest only calls this hook on the
    # initial conftest files, and the initial one is the conftest at rootdir.
    parser.addoption(
        '--reuse-db',
        action='store_true',
        default=False,
        help=(
            'Reuse an existing test database instead of recreating it, and keep it at the '
            'end of the run. A database stamped at an older revision is rebuilt anyway.'
        ),
    )


def pytest_sessionstart() -> None:
    """Abort the whole run, before collection, when PostgreSQL is unreachable."""
    # No `session` argument: pytest matches hook arguments by name, so taking it
    # would shadow the `session` fixture re-exported above.
    try:
        asyncio.run(assert_server_reachable(settings=settings))
    except DatabaseUnreachableError as error:
        raise pytest.UsageError(str(error)) from error
