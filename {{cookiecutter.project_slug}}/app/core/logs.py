import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import override
{%- if cookiecutter.use_multi_tenant == 'yes' %}

from app.core.context import TenantContext, current_tenant_context
{%- endif %}

_RESERVED_RECORD_KEYS: frozenset[str] = frozenset(logging.LogRecord('', 0, '', 0, '', None, None).__dict__) | {
    'message',
    'asctime',
}


def _app_module(pathname: str) -> str | None:
    """The `app/` area a record came from: the domain under `app/modules/`, else the top segment."""
    parts: tuple[str, ...] = Path(pathname).parts
    for index in range(len(parts) - 1):
        if parts[index] != 'app':
            continue
        head: str = parts[index + 1]
        if head == 'modules' and index + 2 < len(parts):
            return parts[index + 2]
        return Path(head).stem
    return None


class JsonLogFormatter(logging.Formatter):
    """Render each record as one JSON object, stamped with its module and the request's context."""

    def __init__(self, *, module_name: str) -> None:
        super().__init__()
        self._module_name = module_name

    @override
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            'timestamp': datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            'level': record.levelname,
            'logger': record.name,
            'module': _app_module(record.pathname) or self._module_name,
            'message': record.getMessage(),
        }
{%- if cookiecutter.use_multi_tenant == 'yes' %}

        tenant: TenantContext | None = current_tenant_context()
        if tenant is not None:
            payload['tenant'] = tenant.codename
{%- endif %}

        if record.exc_info:
            payload['exception'] = self.formatException(record.exc_info)

        payload.update({key: value for key, value in record.__dict__.items() if key not in _RESERVED_RECORD_KEYS})

        return json.dumps(payload, default=str)
