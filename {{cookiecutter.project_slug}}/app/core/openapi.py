from typing import Any

from fastapi import FastAPI
{%- if cookiecutter.use_multi_tenant == 'yes' %}

from app.core.config import settings


def tenant_servers() -> list[dict[str, str]]:
    """Build one OpenAPI `servers` entry per configured tenant, for the docs UI's picker."""
    return [{'url': f'http://{tenant.host}', 'description': tenant.name} for tenant in settings.TENANTS]
{%- endif %}


# A query string cannot carry JSON null, so an optional parameter is optional,
# never nullable.
def drop_null_from_optional_parameters(schema: dict[str, Any]) -> dict[str, Any]:
    for path_item in schema.get('paths', {}).values():
        for operation in path_item.values():
            for parameter in operation.get('parameters', []):
                parameter_schema: dict[str, Any] = parameter.get('schema', {})
                variants: list[dict[str, Any]] | None = parameter_schema.get('anyOf')
                if not variants:
                    continue
                non_null: list[dict[str, Any]] = [variant for variant in variants if variant.get('type') != 'null']
                if len(variants) - len(non_null) != 1 or len(non_null) != 1:
                    continue
                siblings: dict[str, Any] = {key: value for key, value in parameter_schema.items() if key != 'anyOf'}
                parameter['schema'] = {**non_null[0], **siblings}
    return schema


# The document is serialised with nulls stripped, so a required property missing
# from an example was an authored null, and it is put back.
def restore_nulls_dropped_from_examples(schema: dict[str, Any]) -> dict[str, Any]:
    schemas: dict[str, Any] = schema.get('components', {}).get('schemas', {})

    def resolved(node: dict[str, Any]) -> dict[str, Any]:
        reference: str = node.get('$ref', '')
        return schemas.get(reference.rpartition('/')[2], {}) if reference else node

    def restore(value: object, node: dict[str, Any]) -> None:
        node = resolved(node)
        if isinstance(value, list):
            for entry in value:
                restore(entry, node.get('items', {}))
            return
        if not isinstance(value, dict):
            return
        for name in node.get('required') or ():
            value.setdefault(name, None)
        for name, child in (node.get('properties') or {}).items():
            if name in value:
                restore(value[name], child)

    for definition in schemas.values():
        example: object = definition.get('example')
        if isinstance(example, dict | list):
            restore(example, definition)
    return schema


def register_openapi(fastapi_app: FastAPI) -> None:
    """Wrap the app's `openapi()` so every generated document is post-processed."""
    build_schema = fastapi_app.openapi

    def openapi() -> dict[str, Any]:
        schema: dict[str, Any] = restore_nulls_dropped_from_examples(drop_null_from_optional_parameters(build_schema()))
{%- if cookiecutter.use_multi_tenant == 'yes' %}
        schema['servers'] = tenant_servers()
{%- endif %}
        return schema

    fastapi_app.openapi = openapi
