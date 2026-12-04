import re
from typing import Annotated

from pydantic import AwareDatetime, BeforeValidator

# `AwareDatetime` alone parses a numeric string as a Unix timestamp; the
# contract's `format: date-time` means RFC 3339 only.
_NUMERIC_STRING: re.Pattern[str] = re.compile(r'^[+-]?\d+(\.\d+)?$')


def _reject_numeric_timestamp(value: object) -> object:
    if isinstance(value, str) and _NUMERIC_STRING.match(value):
        raise ValueError('Input should be an RFC 3339 datetime string, not a numeric timestamp')
    return value


# Not a PEP 695 alias: a named one makes FastAPI emit a `$ref` instead of
# inlining `type: string, format: date-time` on the parameter.
RFC3339DateTime = Annotated[AwareDatetime, BeforeValidator(_reject_numeric_timestamp)]
