"""Registrations that both contract-fuzzing runners need.

Loaded through the `hooks` key of `schemathesis.toml`, so neither the CLI sweep
(`make test-contract-e2e`) nor the in-process suite names this module. Anything that
must hold however the fuzzer is driven goes here: format strategies, an auth provider
when the API gains authentication, or `map_case`/`before_call` hooks that point
generated cases at resources that exist.
"""

import re

import schemathesis
from hypothesis import strategies as st

# `uuid7` (what pydantic's `UUID7` emits) is not a registered JSON Schema format, so
# without this hypothesis fuzzes UUIDv7 parameters with arbitrary strings.
_UUID7_PATTERN = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}')

schemathesis.openapi.format('uuid7', st.from_regex(_UUID7_PATTERN, fullmatch=True))
