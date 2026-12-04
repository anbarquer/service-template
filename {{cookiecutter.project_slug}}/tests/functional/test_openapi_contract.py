from pathlib import Path
from typing import Any

import yaml
from fastapi import FastAPI
{%- if cookiecutter.use_multi_tenant == 'yes' %}

from app.core.config import settings
{%- endif %}

_SPEC_PATH = Path(__file__).parents[2] / 'openapi.yaml'


def _load_spec() -> dict[str, Any]:
    return yaml.safe_load(_SPEC_PATH.read_text())
{%- if cookiecutter.use_multi_tenant == 'yes' %}


def test_app_openapi_declares_unknown_tenant_error_on_every_operation(app: FastAPI) -> None:
    """Every operation that goes through resolve_tenant documents the 421 response.

    Operations with `x-skip-tenant: true` in the spec bypass resolve_tenant entirely
    and can never return 421, so they are excluded from this check.
    """
    spec = _load_spec()
    generated = app.openapi()

    skip_tenant: set[tuple[str, str]] = {
        (method, path)
        for path, path_item in spec['paths'].items()
        for method, operation in path_item.items()
        if operation.get('x-skip-tenant')
    }

    missing = [
        f'{method.upper()} {path}'
        for path, path_item in generated['paths'].items()
        for method, operation in path_item.items()
        if (method, path) not in skip_tenant and '421' not in operation['responses']
    ]
    assert missing == [], f'operations missing the 421 UnknownTenantError response: {missing}'


def test_app_openapi_declares_one_server_per_tenant(app: FastAPI) -> None:
    generated = app.openapi()

    assert [server['url'] for server in generated['servers']] == [
        f'http://{tenant.host}' for tenant in settings.TENANTS
    ]
{%- endif %}


def test_app_openapi_operation_ids_match_the_spec_file(app: FastAPI) -> None:
    spec = _load_spec()
    generated = app.openapi()

    for path, path_item in spec['paths'].items():
        for method, operation in path_item.items():
            served = generated['paths'][path][method].get('operationId')
            assert served == operation['operationId'], f'{method.upper()} {path}: served {served!r}'


def test_app_openapi_paths_match_the_spec_file(app: FastAPI) -> None:
    spec = _load_spec()
    generated = app.openapi()

    assert generated['paths'].keys() == spec['paths'].keys()
    for path, spec_path_item in spec['paths'].items():
        assert generated['paths'][path].keys() == spec_path_item.keys()


def _success_response_schema_name(operation: dict[str, Any]) -> str | None:
    for status_code, response in operation['responses'].items():
        if not str(status_code).startswith('2'):
            continue
        ref = response.get('content', {}).get('application/json', {}).get('schema', {}).get('$ref')
        return ref.rsplit('/', maxsplit=1)[-1] if ref else None
    return None


def test_app_openapi_response_schemas_match_the_spec_file(app: FastAPI) -> None:
    spec = _load_spec()
    generated = app.openapi()
    generated_schemas = generated['components']['schemas']
    spec_schemas = spec['components']['schemas']

    for path, path_item in spec['paths'].items():
        for method, operation in path_item.items():
            schema_name = _success_response_schema_name(operation)
            if schema_name is None:
                continue
            assert schema_name in generated_schemas, f'{method.upper()} {path}: missing schema {schema_name}'
            assert generated_schemas[schema_name]['properties'].keys() == spec_schemas[schema_name]['properties'].keys()


def test_app_openapi_error_responses_are_documented_as_problem_json(app: FastAPI) -> None:
    generated = app.openapi()

    for path_item in generated['paths'].values():
        for operation in path_item.values():
            for status_code, response in operation['responses'].items():
                if status_code.startswith('2'):
                    continue
                content = response.get('content', {})
                if content:
                    assert 'application/problem+json' in content
                    assert 'application/json' not in content


def test_optional_query_parameters_are_not_documented_as_nullable(app: FastAPI) -> None:
    generated = app.openapi()

    for path, path_item in generated['paths'].items():
        for method, operation in path_item.items():
            for parameter in operation.get('parameters', []):
                variants = parameter['schema'].get('anyOf', [])
                nullable = [variant for variant in variants if variant.get('type') == 'null']
                assert not nullable, f'{method.upper()} {path}: {parameter["name"]} is documented as nullable'


def test_query_parameter_types_match_the_spec_file(app: FastAPI) -> None:
    spec = _load_spec()
    generated = app.openapi()

    for path, path_item in spec['paths'].items():
        for method, operation in path_item.items():
            declared = {
                parameter['name']: parameter['schema']
                for parameter in operation.get('parameters', [])
                if parameter.get('in') == 'query'
            }
            if not declared:
                continue
            live = {
                parameter['name']: parameter['schema']
                for parameter in generated['paths'][path][method].get('parameters', [])
            }
            for name, schema in declared.items():
                assert name in live, f'{method.upper()} {path}: query parameter {name} is missing'
                assert live[name].get('type') == schema.get('type'), f'{name}: type differs'
                if 'format' in schema:
                    assert live[name].get('format') == schema['format'], f'{name}: format differs'
                if 'enum' in schema.get('items', {}):
                    assert live[name]['items']['enum'] == schema['items']['enum'], f'{name}: enum differs'
                # A scalar enum param is not repeatable, so its `enum` sits on
                # the parameter's own schema rather than under `items`.
                if 'enum' in schema:
                    live_schema = live[name]
                    # A single-value `Literal` renders as `const`, not a
                    # one-item `enum`: Pydantic's shorthand, not drift.
                    live_enum = live_schema['enum'] if 'enum' in live_schema else [live_schema.get('const')]
                    assert live_enum == schema['enum'], f'{name}: enum differs'


def _nullable(schema: dict[str, Any]) -> bool:
    if schema.get('type') == 'null':
        return True
    return any(branch.get('type') == 'null' for branch in schema.get('anyOf', []) + schema.get('oneOf', []))


def test_app_openapi_nullability_matches_the_spec_file(app: FastAPI) -> None:
    """A property the app can answer with `null` has to say so in the spec too.

    The schema comparison above only lines up property *names*, so it passes a field
    the app serves as nullable and the spec publishes as a plain string.
    """
    spec_schemas = _load_spec()['components']['schemas']
    generated_schemas = app.openapi()['components']['schemas']

    compared: list[str] = []
    divergent: list[str] = []
    for name, schema in spec_schemas.items():
        for prop, declared in (schema.get('properties') or {}).items():
            served = (generated_schemas.get(name, {}).get('properties') or {}).get(prop)
            if served is None:
                continue
            compared.append(f'{name}.{prop}')
            if _nullable(declared) != _nullable(served):
                divergent.append(f'{name}.{prop}')

    assert compared, 'no property was compared — the scan found nothing, so this test verifies nothing'
    assert not divergent, (
        f'these properties disagree on nullability with the served document: {divergent}. '
        'OpenAPI 3.1 dropped `nullable: true` — use `anyOf` with a `type: "null"` branch.'
    )


def _missing_required_keys(example: object, schema: dict[str, Any], schemas: dict[str, Any]) -> list[str]:
    """Required properties absent from `example`, at any depth, as dotted paths."""
    reference = schema.get('$ref', '')
    resolved = schemas.get(reference.rpartition('/')[2], {}) if reference else schema
    if isinstance(example, list):
        return [
            gap
            for index, entry in enumerate(example)
            for gap in _missing_required_keys(entry, resolved.get('items', {}), schemas)
        ]
    if not isinstance(example, dict):
        return []
    gaps = [name for name in resolved.get('required') or () if name not in example]
    for name, child in (resolved.get('properties') or {}).items():
        if name in example:
            gaps += [f'{name}.{gap}' for gap in _missing_required_keys(example[name], child, schemas)]
    return gaps


def test_every_served_example_carries_every_required_property(app: FastAPI) -> None:
    """A required key missing from an example documents a payload the API never emits."""
    schemas = app.openapi()['components']['schemas']
    checked = 0
    incomplete: dict[str, list[str]] = {}
    for name, schema in schemas.items():
        example = schema.get('example')
        if example is None:
            continue
        checked += 1
        if gaps := _missing_required_keys(example, schema, schemas):
            incomplete[name] = gaps

    assert checked, 'no schema carried an example, so this test verified nothing'
    assert not incomplete, f'examples missing required properties: {incomplete}'
