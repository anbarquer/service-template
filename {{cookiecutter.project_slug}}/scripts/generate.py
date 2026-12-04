#!/usr/bin/env python3
"""
Generate controller base classes and routers from an OpenAPI 3.x spec.

Module-first layout — for each tag group the script writes:
  app/modules/<module>/generated/__init__.py         (always overwritten)
  app/modules/<module>/generated/controller_base.py  — ABC       (always overwritten)
  app/modules/<module>/generated/router.py           — FastAPI routes (always overwritten)
  app/modules/<module>/controller.py                 — concrete stub (skipped if exists, unless --force)

where <module> is the tag normalised to snake_case (e.g. tag "user-management" -> "user_management").

The tag as written in the spec is preserved verbatim for the FastAPI `tags=[...]`
argument and for the OpenAPI operationId reversal; only the Python package name is
normalised.

Everything under a module's `generated/` directory is fully derived from the spec.
It is wiped and rebuilt on every run: never edit it, never commit it.

Usage:
    python scripts/generate.py openapi.yaml
    python scripts/generate.py openapi.yaml --stubs          # also write controller stubs
    python scripts/generate.py openapi.yaml --stubs --force  # overwrite controller stubs
    python scripts/generate.py openapi.yaml --tag items      # only process one tag
    python scripts/generate.py openapi.yaml --app-dir app --modules-dir modules
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from collections import defaultdict
from http import HTTPStatus
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore[assignment]

_AUTOGEN = """\
# This file is AUTO-GENERATED from the OpenAPI spec.
# Do not edit manually — run `python scripts/generate.py <spec>` to regenerate.
# Everything under this `generated/` directory is wiped and rebuilt on each run.
"""

_OPENAPI_TO_PYTHON: dict[str, str] = {
    'integer': 'int',
    'string': 'str',
    'boolean': 'bool',
    'number': 'float',
    'null': 'None',
}

# `format` overrides the plain type mapping above. `RFC3339DateTime` and not a
# bare `AwareDatetime`, which also accepts a numeric string as a timestamp.
_OPENAPI_FORMAT_TO_PYTHON: dict[tuple[str, str], str] = {
    ('string', 'date-time'): 'RFC3339DateTime',
}

# Types emitted by `_schema_to_type` that need an import, and where from.
# A schema shared by several domains lives in core, not in `{pkg}.schemas`.
_TYPE_IMPORT_SOURCES: dict[str, str] = {
    'Any': 'typing',
    'Literal': 'typing',
    'RFC3339DateTime': 'app.core.params',
}

_FIRST_PARTY_TYPE_SOURCES = ('app.core.params',)

# The raw response an operation returns when its success media type is not
# JSON; FastAPI sends it as is, without a response model.
_FASTAPI_RESPONSE_TYPE = 'Response'

# `_collect_schema_refs` recognises a domain schema by capitalisation, so a
# capitalised name from anywhere else has to be listed here or it is imported.
_NON_SCHEMA_TYPE_NAMES = frozenset({*_TYPE_IMPORT_SOURCES, 'None', _FASTAPI_RESPONSE_TYPE})

# Error-response schemas that live in `app/core/errors.py`, so they are
# imported from core rather than from `{pkg}.schemas`.
_CORE_ERROR_SCHEMAS = {'ProblemDetail', 'ValidationProblemDetail'}

_HTTP_METHODS = ('get', 'post', 'put', 'patch', 'delete')

_HTTP_METHOD_MAP = {
    'GET': 'get',
    'POST': 'post',
    'PUT': 'put',
    'PATCH': 'patch',
    'DELETE': 'delete',
}

# fastapi param-location -> the fastapi helper used in the router signature
_PARAM_HELPER = {
    'query': 'Query',
    'header': 'Header',
}


def _normalise_module(tag: str) -> str:
    s = re.sub(r'[^0-9a-zA-Z]+', '_', tag).strip('_').lower()
    if not s:
        raise ValueError(f'tag {tag!r} normalises to an empty module name')
    if s[0].isdigit():
        s = f'_{s}'
    return s


def _to_pascal(s: str) -> str:
    return ''.join(w.capitalize() for w in re.split(r'[^0-9a-zA-Z]+', s) if w)


def _ref_name(ref: str) -> str:
    return ref.rsplit('/', maxsplit=1)[-1]



def _schema_to_type(schema: dict[str, Any]) -> str:
    if not schema:
        return 'Any'

    ref = schema.get('$ref')
    if ref:
        return _ref_name(ref)

    any_of: list[dict[str, Any]] | None = schema.get('anyOf') or schema.get('oneOf')
    if any_of:
        types = [_schema_to_type(s) for s in any_of]
        has_null = 'None' in types
        non_null = [t for t in types if t != 'None']
        base = ' | '.join(dict.fromkeys(non_null))  # dedupe, keep order
        return f'{base} | None' if has_null else base

    t = schema.get('type', '')
    if isinstance(t, list):  # OpenAPI 3.1 allows type: [string, "null"]
        has_null = 'null' in t
        non_null = [x for x in t if x != 'null']
        base = ' | '.join(_OPENAPI_TO_PYTHON.get(x, 'Any') for x in non_null) or 'Any'
        return f'{base} | None' if has_null else base
    if t == 'array':
        inner = _schema_to_type(schema.get('items', {}))
        return f'list[{inner}]'
    if t == 'object':
        return 'dict[str, Any]'

    # An enum becomes `Literal`, not the bare type: otherwise the signature
    # accepts anything and the documented 422 never happens.
    enum_values = schema.get('enum')
    if enum_values:
        return f'Literal[{", ".join(repr(v) for v in enum_values)}]'

    fmt = schema.get('format')
    if isinstance(t, str) and isinstance(fmt, str) and (t, fmt) in _OPENAPI_FORMAT_TO_PYTHON:
        return _OPENAPI_FORMAT_TO_PYTHON[(t, fmt)]

    return _OPENAPI_TO_PYTHON.get(t, 'Any')


def _signature_types(ops: list[dict[str, Any]]) -> str:
    types: list[str | None] = []
    for op in ops:
        types.append(op['return_type'])
        types.append(op.get('body_type'))
        types += [p['type'] for p in op['path_params'] + op['query_params'] + op['header_params']]
    return ' '.join(t for t in types if t)


def _needed_type_names(ops: list[dict[str, Any]], source: str) -> list[str]:
    haystack = _signature_types(ops)
    return sorted(
        name
        for name, name_source in _TYPE_IMPORT_SOURCES.items()
        if name_source == source and re.search(rf'\b{name}\b', haystack)
    )


def _type_imports(ops: list[dict[str, Any]], source: str) -> list[str]:
    # One list per source module: `generated/` is excluded from lint, so
    # nothing downstream will sort these imports for us.
    names = _needed_type_names(ops, source)
    return [f'from {source} import {", ".join(names)}'] if names else []


def _first_party_type_imports(ops: list[dict[str, Any]]) -> list[str]:
    return [line for source in _FIRST_PARTY_TYPE_SOURCES for line in _type_imports(ops, source)]



def _extract_func_name(operation_id: str, path: str, method: str) -> str:
    # FastAPI builds the id as func_name + re.sub('[^0-9a-zA-Z_]', '_', path)
    # + '_' + method; this undoes that.
    path_part = re.sub(r'[^0-9a-zA-Z_]', '_', path)
    suffix = f'{path_part}_{method.lower()}'
    if operation_id.endswith(suffix):
        return operation_id[: -len(suffix)].rstrip('_')
    m_suffix = f'_{method.lower()}'
    if operation_id.endswith(m_suffix):
        return operation_id[: -len(m_suffix)]
    return operation_id


def _success_response(
    responses: dict[str, Any],
) -> tuple[int, dict[str, Any], dict[str, Any] | None, str | None]:
    # An `anyOf` of array branches renders as an empty sample in ReDoc, so the
    # media type object comes back for its `example` (Redocly/redoc#2676).
    # The last item is the success media type when it is not JSON, else None.
    for code, resp in responses.items():
        if str(code).startswith('2'):
            content = resp.get('content', {})
            media_type = next(iter(content)) if content and 'application/json' not in content else None
            media_object = content.get(media_type or 'application/json', {})
            schema = media_object.get('schema', {})
            try:
                status = int(code)
            except ValueError:
                status = 200
            return status, schema, media_object, media_type
    return 200, {}, None, None


def _error_responses(responses: dict[str, Any], spec: dict[str, Any]) -> list[dict[str, Any]]:
    # A response object may itself be a `$ref` into `components.responses`;
    # that indirection is resolved here so callers see a flat dict.
    errors: list[dict[str, Any]] = []
    for code, resp in responses.items():
        if str(code).startswith('2'):
            continue
        if '$ref' in resp:
            resp = spec.get('components', {}).get('responses', {}).get(_ref_name(resp['$ref']), {})
        content = resp.get('content', {})
        media_type = next(iter(content), None)
        media_object = content.get(media_type, {}) if media_type else {}
        schema = media_object.get('schema', {})
        try:
            status = int(code)
        except ValueError:
            continue
        # A `oneOf` of refs documents every branch; anything else documents none.
        branches = schema.get('oneOf', [schema])
        errors.append(
            {
                'status_code': status,
                'description': resp.get('description', ''),
                'schema_refs': [_ref_name(b['$ref']) for b in branches] if all('$ref' in b for b in branches) else [],
                'media_type': media_type,
                'example': media_object.get('example'),
                'examples': media_object.get('examples'),
            }
        )
    return errors


_STATUS_CONST_RENAMES = {
    'HTTP_413_REQUEST_ENTITY_TOO_LARGE': 'HTTP_413_CONTENT_TOO_LARGE',
    'HTTP_414_REQUEST_URI_TOO_LONG': 'HTTP_414_URI_TOO_LONG',
    'HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE': 'HTTP_416_RANGE_NOT_SATISFIABLE',
    'HTTP_422_UNPROCESSABLE_ENTITY': 'HTTP_422_UNPROCESSABLE_CONTENT',
}


def _status_const(code: int) -> str:
    # `HTTPStatus(code).name` matches starlette's constant suffixes verbatim.
    # RFC 9110 renamed a few, which is what `_STATUS_CONST_RENAMES` covers.
    name = f'HTTP_{code}_{HTTPStatus(code).name}'
    name = _STATUS_CONST_RENAMES.get(name, name)
    return f'status.{name}'


def _render_responses_kwarg(
    error_responses: list[dict[str, Any]],
    status_code: int = 200,
    success_examples: dict[str, Any] | None = None,
    success_example: Any = None,
    success_media_type: str | None = None,
    success_schema: dict[str, Any] | None = None,
) -> str | None:
    # An explicit `content` mapping, not the `model` shorthand: FastAPI would
    # document it under the route's default media type, not problem+json.
    entries: list[str] = []
    for er in error_responses:
        fields = [f'"description": {er["description"]!r}']
        if er['schema_refs'] and er['media_type']:
            resolved = [f'resolve_error_schema({ref})' for ref in er['schema_refs']]
            schema = resolved[0] if len(resolved) == 1 else f'{{"oneOf": [{", ".join(resolved)}]}}'
            media_fields = [f'"schema": {schema}']
            if er['examples'] is not None:
                media_fields.append(f'"examples": {er["examples"]!r}')
            elif er['example'] is not None:
                media_fields.append(f'"example": {er["example"]!r}')
            fields.append(f'"content": {{{er["media_type"]!r}: {{{", ".join(media_fields)}}}}}')
        entries.append(f'{_status_const(er["status_code"])}: {{{", ".join(fields)}}}')
    if success_media_type is not None or success_examples is not None or success_example is not None:
        media_fields = []
        if success_media_type is not None and success_schema:
            media_fields.append(f'"schema": {success_schema!r}')
        if success_examples is not None:
            media_fields.append(f'"examples": {success_examples!r}')
        elif success_example is not None:
            media_fields.append(f'"example": {success_example!r}')
        media_type = success_media_type or 'application/json'
        fields = [f'"content": {{{media_type!r}: {{{", ".join(media_fields)}}}}}']
        entries.append(f'{_status_const(status_code)}: {{{", ".join(fields)}}}')
    if not entries:
        return None
    return f'responses={{{", ".join(entries)}}}'


def _py_default(raw: Any) -> str:
    if isinstance(raw, bool):
        return 'True' if raw else 'False'
    if isinstance(raw, (int, float)):
        return repr(raw)
    if isinstance(raw, str):
        return repr(raw)
    if raw is None:
        return 'None'
    return repr(raw)


_CONSTRAINT_KEYWORDS = {
    'minimum': 'ge',
    'maximum': 'le',
    'minLength': 'min_length',
    'maxLength': 'max_length',
    # Array bounds land on the same FastAPI kwargs as the string ones: on a
    # `list[...]` parameter they constrain the number of items.
    'minItems': 'min_length',
    'maxItems': 'max_length',
    'pattern': 'pattern',
}


def _param_constraints(schema: dict[str, Any]) -> dict[str, Any]:
    return {py_key: schema[key] for key, py_key in _CONSTRAINT_KEYWORDS.items() if key in schema}


def _param_metadata(p: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    # FastAPI rebuilds each parameter schema from the annotation, so a `format`
    # or example reaches the served document only if it is emitted here.
    extra: dict[str, Any] = {}
    schema_type = schema.get('type')
    fmt = schema.get('format')
    # date-time is excluded: its Python counterpart already makes FastAPI emit
    # the format, and a second source is the only way the two could disagree.
    if isinstance(fmt, str) and (schema_type, fmt) not in _OPENAPI_FORMAT_TO_PYTHON:
        extra['format'] = fmt
    example = p.get('example', schema.get('example'))
    if example is not None:
        extra['examples'] = [example]
    return {'json_schema_extra': extra} if extra else {}


def _parse_param(p: dict[str, Any]) -> dict[str, Any]:
    schema = p.get('schema', {})
    py_type = _schema_to_type(schema)
    required = bool(p.get('required', False))
    location = p.get('in')
    has_default = 'default' in schema
    default_literal = _py_default(schema['default']) if has_default else None
    return {
        'name': p['name'],
        'py_name': _normalise_param_name(p['name']),
        'raw_name': p['name'],
        'type': py_type,
        'in': location,
        'required': required,
        'has_default': has_default,
        'default': default_literal,
        'constraints': _param_constraints(schema),
        'metadata': _param_metadata(p, schema),
    }


def _normalise_param_name(name: str) -> str:
    s = re.sub(r'[^0-9a-zA-Z_]+', '_', name).strip('_').lower()
    if not s:
        s = 'param'
    if s[0].isdigit():
        s = f'_{s}'
    return s


def _merge_params(path_item: dict[str, Any], op: dict[str, Any]) -> list[dict[str, Any]]:
    # OpenAPI: operation-level parameters override path-item-level ones with
    # the same (name, in), and path-item-level ones apply to every operation.
    combined: dict[tuple[str, str], dict[str, Any]] = {}
    for p in path_item.get('parameters', []) or []:
        if 'in' in p and 'name' in p:
            combined[(p['name'], p['in'])] = p
    for p in op.get('parameters', []) or []:
        if 'in' in p and 'name' in p:
            combined[(p['name'], p['in'])] = p
    return [_parse_param(p) for p in combined.values()]


def _reject_unsupported_auth(op: dict[str, Any]) -> None:
    # Nothing in this service verifies credentials, so a protected-looking
    # operation would silently be public.
    declared = [key for key in ('security', 'x-required-permissions', 'x-scope-aware') if op.get(key)]
    if declared:
        raise ValueError(
            f"operation '{op.get('operationId')}' declares {declared}, but this service has no authentication "
            'gate yet: add one to app/core and teach the generator to attach it before publishing protected routes.'
        )


def _parse_operations(spec: dict[str, Any]) -> dict[str, dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = {}
    for path, path_item in spec.get('paths', {}).items():
        for method, op in path_item.items():
            if method not in _HTTP_METHODS:
                continue
            tag = (op.get('tags') or ['default'])[0]
            module = _normalise_module(tag)

            params = _merge_params(path_item, op)
            path_params = [p for p in params if p['in'] == 'path']
            query_params = [p for p in params if p['in'] == 'query']
            header_params = [p for p in params if p['in'] == 'header']
            _reject_unsupported_auth(op)

            body_type: str | None = None
            body_required = True
            body_is_form = False
            rb = op.get('requestBody')
            if rb:
                content = rb.get('content', {})
                s = content.get('application/json', {}).get('schema', {})
                if s:
                    body_type = _schema_to_type(s)
                else:
                    multipart_schema = content.get('multipart/form-data', {}).get('schema', {})
                    if multipart_schema:
                        # FastAPI publishes an inline form body as `Body_<operationId>`.
                        if '$ref' not in multipart_schema:
                            raise ValueError(
                                f"operation '{op.get('operationId')}': a multipart/form-data body must $ref "
                                f'a component schema, not declare one inline'
                            )
                        body_type = _ref_name(multipart_schema['$ref'])
                        body_is_form = True
                body_required = bool(rb.get('required', False))

            status_code, success_schema, success_media_object, success_media_type = _success_response(
                op.get('responses', {})
            )
            if success_media_type is not None:
                return_type = _FASTAPI_RESPONSE_TYPE
            else:
                return_type = _schema_to_type(success_schema) if success_schema else 'None'
            error_responses = _error_responses(op.get('responses', {}), spec)
            success_examples = success_media_object.get('examples') if success_media_object else None
            success_example = success_media_object.get('example') if success_media_object else None

            op_id = op.get('operationId', f'{method}_{path}')
            func_name = _extract_func_name(op_id, path, method)

            groups.setdefault(module, {'tag': tag, 'ops': []})
            groups[module]['ops'].append(
                {
                    'path': path,
                    'method': method.upper(),
                    'func_name': func_name,
                    'operation_id': op.get('operationId'),
                    'path_params': path_params,
                    'query_params': query_params,
                    'header_params': header_params,
                    'body_type': body_type,
                    'body_required': body_required,
                    'body_is_form': body_is_form,
                    'return_type': return_type,
                    'status_code': status_code,
                    'error_responses': error_responses,
                    'success_examples': success_examples,
                    'success_example': success_example,
                    'success_media_type': success_media_type,
                    'success_schema': success_schema,
                    'skip_tenant': bool(op.get('x-skip-tenant', False)),
                }
            )
    return groups


def _sort_ops(ops: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # FastAPI matches in registration order, so '/items/stats' has to be
    # declared before '/items/{item_id}' or the dynamic route shadows it.

    def key(op: dict[str, Any]) -> tuple[Any, ...]:
        segs = [s for s in op['path'].split('/') if s]
        # A dynamic segment sorts after any static one at the same depth.
        seg_key = tuple((1, '') if s.startswith('{') else (0, s) for s in segs)
        return (seg_key, len(segs), op['method'])

    return sorted(ops, key=key)


_MIN_PATHS_FOR_SHARED_PREFIX = 2


def _router_prefix(paths: list[str]) -> str:
    # A single path has nothing to share a prefix with: computing one from it alone
    # would swallow the whole static portion of that one route into the router,
    # leaving a near-empty operation decorator. A module only gets a shared prefix
    # once it has two or more paths that actually agree on a common ancestor.
    if not paths or len(paths) < _MIN_PATHS_FOR_SHARED_PREFIX:
        return ''
    split = [p.split('/') for p in paths]
    common: list[str] = []
    for parts in zip(*split, strict=False):
        unique = set(parts)
        first = next(iter(unique))
        if len(unique) == 1 and not first.startswith('{'):
            common.append(first)
        else:
            break
    prefix = '/'.join(common)
    # Every path ends in '/', so `common`'s last segment is '' and the join
    # would end in '/', which APIRouter rejects; `_relative_path` restores it.
    if prefix.endswith('/') and prefix != '/':
        prefix = prefix[:-1]
    return prefix


def _relative_path(path: str, prefix: str) -> str:
    rel = path[len(prefix) :]
    return rel if rel else ''


def _path_segments(path: str) -> tuple[str, ...]:
    return tuple(s for s in path.split('/') if s)


def _sibling_literal_segments(ops: list[dict[str, Any]]) -> dict[tuple[str, ...], frozenset[str]]:
    """Map each segment-prefix to the literal (non-parameter) segments used next.

    A wildcard segment sharing a prefix with these must not also match them, or it
    silently absorbs a sibling's own literal path for any method the two share.
    """
    by_prefix: dict[tuple[str, ...], set[str]] = defaultdict(set)
    for op in ops:
        segments = _path_segments(op['path'])
        for i, segment in enumerate(segments):
            if not segment.startswith('{'):
                by_prefix[segments[:i]].add(segment)
    return {prefix: frozenset(words) for prefix, words in by_prefix.items()}


def _param_exclusions(
    path: str, sibling_map: dict[tuple[str, ...], frozenset[str]]
) -> dict[str, frozenset[str]]:
    """Map each `{name}` segment in `path` to the sibling literal words it must not match."""
    segments = _path_segments(path)
    exclusions: dict[str, frozenset[str]] = {}
    for i, segment in enumerate(segments):
        if segment.startswith('{') and segment.endswith('}'):
            words = sibling_map.get(segments[:i], frozenset())
            if words:
                exclusions[segment[1:-1]] = words
    return exclusions


def _convertor_key(words: frozenset[str]) -> str:
    return 'not_' + '_'.join(re.sub(r'\W', '_', word) for word in sorted(words))


def _convertor_regex(words: frozenset[str]) -> str:
    alternatives = '|'.join(re.escape(word) for word in sorted(words))
    return f'(?!(?:{alternatives})(?:/|$))[^/]+'


def _collect_schema_refs(ops: list[dict[str, Any]]) -> set[str]:
    refs: set[str] = set()
    for op in ops:
        candidates = [op['return_type'], op.get('body_type')]
        candidates += [p['type'] for p in op['path_params']]
        candidates += [p['type'] for p in op['query_params']]
        candidates += [p['type'] for p in op['header_params']]
        for t in candidates:
            if not t:
                continue
            # A `Literal[...]` holds values, not schema names, and its commas
            # would survive the split below as bogus refs. Drop it first.
            t = re.sub(r'Literal\[[^\]]*\]', '', t)
            m = re.match(r'list\[(.+?)\]', t)
            raw = m.group(1) if m else t
            for part in re.split(r'\s*\|\s*', raw):
                part = part.strip().removeprefix('list[').removesuffix(']')
                # Capitalised means schema here, so anything capitalised from
                # elsewhere has to be excluded by name.
                if part and part[0].isupper() and part not in _NON_SCHEMA_TYPE_NAMES:
                    refs.add(part)
    return refs



def _abc_params(op: dict[str, Any]) -> str:
    # Path, query, header, then body. Required params must precede defaulted
    # ones, which is a Python rule, not a preference.
    required: list[str] = []
    optional: list[str] = []

    for p in op['path_params']:
        required.append(f'{p["py_name"]}: {p["type"]}')

    for p in op['query_params'] + op['header_params']:
        if p['has_default']:
            optional.append(f'{p["py_name"]}: {p["type"]} = {p["default"]}')
        elif not p['required']:
            nullable = p['type'] if '| None' in p['type'] else f'{p["type"]} | None'
            optional.append(f'{p["py_name"]}: {nullable} = None')
        else:
            required.append(f'{p["py_name"]}: {p["type"]}')

    if op['body_type']:
        if op['body_required']:
            required.append(f'payload: {op["body_type"]}')
        else:
            optional.append(f'payload: {op["body_type"]} | None = None')

    return ', '.join(required + optional)


def _router_params(op: dict[str, Any], ctrl_annotation: str) -> str:
    required: list[str] = []
    optional: list[str] = []

    for p in op['path_params']:
        if p['metadata']:
            # `Annotated`, not `= Path(...)`: a default here would make any
            # required parameter emitted after it a syntax error.
            meta = ', '.join(f'{k}={v!r}' for k, v in p['metadata'].items())
            required.append(f'{p["py_name"]}: Annotated[{p["type"]}, Path({meta})]')
        else:
            required.append(f'{p["py_name"]}: {p["type"]}')

    if op['body_type']:
        body = op['body_type'] if op['body_required'] else f'{op["body_type"]} | None'
        # `File()` makes FastAPI read the model's fields from the multipart form.
        annotation = f'Annotated[{body}, File()]' if op['body_is_form'] else body
        if op['body_required']:
            required.append(f'payload: {annotation}')
        else:
            optional.append(f'payload: {annotation} = None')

    for p in op['query_params'] + op['header_params']:
        helper = _PARAM_HELPER[p['in']]
        alias = '' if p['py_name'] == p['raw_name'] else f", alias='{p['raw_name']}'"
        extra = ''.join(f', {k}={v!r}' for k, v in {**p['constraints'], **p['metadata']}.items())
        if p['has_default']:
            optional.append(f'{p["py_name"]}: {p["type"]} = {helper}({p["default"]}{alias}{extra})')
        elif not p['required']:
            nullable = p['type'] if '| None' in p['type'] else f'{p["type"]} | None'
            optional.append(f'{p["py_name"]}: {nullable} = {helper}(None{alias}{extra})')
        else:
            # required query/header: use Ellipsis so FastAPI marks it required
            required.append(f'{p["py_name"]}: {p["type"]} = {helper}(...{alias}{extra})')

    optional.append(f'ctrl: {ctrl_annotation} = Depends(get_controller)')

    return ', '.join(required + optional)


_MAX_LINE = 120


def _split_top_level(params: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    current = ''
    for ch in params:
        if ch in '[(':
            depth += 1
        elif ch in '])':
            depth -= 1
        if ch == ',' and depth == 0:
            parts.append(current.strip())
            current = ''
        else:
            current += ch
    if current.strip():
        parts.append(current.strip())
    return parts


def _render_def(indent: str, name: str, params: str, ret: str, tail: str) -> list[str]:
    one_line = f'{indent}async def {name}({params}) -> {ret}{tail}'
    if len(one_line) <= _MAX_LINE:
        return [one_line]
    # multi-line: one param per line, trailing comma (ruff keeps it expanded)
    parts = _split_top_level(params) if params else []
    lines = [f'{indent}async def {name}(']
    for p in parts:
        lines.append(f'{indent}    {p},')
    lines.append(f'{indent}) -> {ret}{tail}')
    return lines


def _call_args(op: dict[str, Any]) -> str:
    args: list[str] = []
    for p in op['path_params']:
        args.append(f'{p["py_name"]}={p["py_name"]}')
    if op['body_type']:
        args.append('payload=payload')
    for p in op['query_params'] + op['header_params']:
        args.append(f'{p["py_name"]}={p["py_name"]}')
    return ', '.join(args)



def generate_base(module: str, ops: list[dict[str, Any]], pkg: str) -> str:
    pascal = _to_pascal(module)
    schemas = _collect_schema_refs(ops)

    lines: list[str] = [_AUTOGEN, '', 'from abc import ABC, abstractmethod']
    lines += _type_imports(ops, 'typing')
    third_party = _type_imports(ops, 'pydantic')
    if any(op['success_media_type'] for op in ops):
        third_party.append(f'from fastapi import {_FASTAPI_RESPONSE_TYPE}')
    if third_party:
        lines += ['', *sorted(third_party)]
    first_party = _first_party_type_imports(ops)
    if schemas:
        first_party.append(f'from {pkg}.schemas import {", ".join(sorted(schemas))}')
    if first_party:
        lines += ['', *sorted(first_party)]
    lines += ['', '', f'class Abstract{pascal}Controller(ABC):']

    for op in ops:
        sig = _abc_params(op)
        params = f'self, {sig}' if sig else 'self'
        lines += ['', '    @abstractmethod']
        lines += _render_def('    ', op['func_name'], params, op['return_type'], ': ...')
    lines.append('')
    return '\n'.join(lines)


def generate_router(module: str, ops: list[dict[str, Any]], pkg: str, multi_tenant: bool) -> str:
    pascal = _to_pascal(module)
    schemas = _collect_schema_refs(ops)
    core_error_schemas = {
        ref for op in ops for er in op['error_responses'] for ref in er['schema_refs'] if ref in _CORE_ERROR_SCHEMAS
    }
    # Domain-specific error schemas (not from app.core.errors) must also be
    # imported from {pkg}.schemas so that resolve_error_schema can reference them.
    domain_error_schemas: set[str] = {
        ref for op in ops for er in op['error_responses'] for ref in er['schema_refs'] if ref not in _CORE_ERROR_SCHEMAS
    }
    schemas |= domain_error_schemas
    prefix = _router_prefix([op['path'] for op in ops])
    ctrl_annotation = f'Abstract{pascal}Controller'

    sibling_map = _sibling_literal_segments(ops)
    op_exclusions: list[dict[str, frozenset[str]]] = [_param_exclusions(op['path'], sibling_map) for op in ops]
    convertors: dict[str, frozenset[str]] = {}
    for exclusions in op_exclusions:
        for words in exclusions.values():
            convertors[_convertor_key(words)] = words

    fastapi_names = ['APIRouter', 'Depends']
    if any(op['query_params'] for op in ops):
        fastapi_names.append('Query')
    if any(op['header_params'] for op in ops):
        fastapi_names.append('Header')
    # Only when a path parameter carries metadata, so routers that gain
    # nothing stay byte-identical.
    annotated_path_params = any(p['metadata'] for op in ops for p in op['path_params'])
    if annotated_path_params:
        fastapi_names.append('Path')
    if any(op['status_code'] != 200 or op['error_responses'] or op['success_media_type'] for op in ops):
        fastapi_names.append('status')
    form_bodies = any(op['body_is_form'] for op in ops)
    if form_bodies:
        fastapi_names.append('File')
    if any(op['success_media_type'] for op in ops):
        fastapi_names.append(_FASTAPI_RESPONSE_TYPE)

    # When every operation in the module declares `x-skip-tenant: true` the
    # router omits `resolve_tenant` entirely — the endpoint must be reachable
    # without a matching Host header (e.g. load-balancer health checks hitting
    # the container IP directly).
    skipping: list[str] = [op['func_name'] for op in ops if op.get('skip_tenant', False)]
    if multi_tenant and skipping and len(skipping) != len(ops):
        # The gate is router-wide, so a partial skip would silently gate those operations.
        raise ValueError(
            f"tag '{module}' mixes x-skip-tenant operations {skipping} with gated ones; "
            'move the ungated operations to a tag of their own.'
        )
    router_skips_tenant: bool = not multi_tenant or bool(skipping)

    first_party = [
        f'from {pkg}.controller import get_controller',
        f'from {pkg}.generated.controller_base import Abstract{pascal}Controller',
    ]
    if not router_skips_tenant:
        first_party.append('from app.core.tenancy import resolve_tenant')
    first_party.extend(_first_party_type_imports(ops))
    if core_error_schemas:
        # `_render_responses_kwarg` calls `resolve_error_schema` on each core
        # error schema, so it is needed whenever one of them is imported.
        error_names = sorted({*core_error_schemas, 'resolve_error_schema'})
        first_party.append(f'from app.core.errors import {", ".join(error_names)}')
    if schemas:
        first_party.append(f'from {pkg}.schemas import {", ".join(sorted(schemas))}')
    first_party.sort()

    lines: list[str] = [_AUTOGEN, '']
    # `Annotated` is added by hand: imports are decided by scanning the emitted
    # type strings, and this one is wrapped around a param, not around a type.
    typing_names = _needed_type_names(ops, 'typing')
    if annotated_path_params or form_bodies:
        typing_names = sorted({*typing_names, 'Annotated'})
    typing_imports = [f'from typing import {", ".join(typing_names)}'] if typing_names else []
    if typing_imports:
        lines += [*typing_imports, '']
    third_party = [
        f'from fastapi import {", ".join(sorted(set(fastapi_names)))}',
        *_type_imports(ops, 'pydantic'),
    ]
    if convertors:
        third_party.append('from starlette.convertors import Convertor, register_url_convertor')
    third_party.sort()
    lines += third_party
    lines += [
        '',
        *first_party,
    ]
    if convertors:
        lines += [
            '',
            '',
            'class _NotSegmentConvertor(Convertor[str]):',
            '    """A path segment that must not equal one of a sibling route\'s own literals."""',
            '',
            '    def convert(self, value: str) -> str:',
            '        return value',
            '',
            '    def to_string(self, value: str) -> str:',
            '        return value',
        ]
        class_names: dict[str, str] = {
            key: '_' + ''.join(part.capitalize() for part in key.split('_')) + 'Convertor' for key in sorted(convertors)
        }
        for key, class_name in class_names.items():
            lines += [
                '',
                '',
                f'class {class_name}(_NotSegmentConvertor):',
                f'    regex = {_convertor_regex(convertors[key])!r}',
            ]
        lines += ['', '']
        lines += [f"register_url_convertor('{key}', {class_name}())" for key, class_name in class_names.items()]
    router_args = [f"prefix='{prefix}'", f"tags=['{module}']"]
    # `resolve_tenant` first: the tenant must be known before any other gate or domain logic runs.
    if not router_skips_tenant:
        router_args.append('dependencies=[Depends(resolve_tenant)]')
    lines += [
        '',
        '',
        f"router = APIRouter({', '.join(router_args)})",
    ]

    for op, exclusions in zip(ops, op_exclusions, strict=True):
        rel = _relative_path(op['path'], prefix)
        for name, words in exclusions.items():
            rel = rel.replace(f'{{{name}}}', f'{{{name}:{_convertor_key(words)}}}')
        method_fn = _HTTP_METHOD_MAP[op['method']]
        decorator_args = [f"'{rel}'"]
        if op['operation_id']:
            decorator_args.append(f"operation_id={op['operation_id']!r}")
        if op['success_media_type'] is not None:
            decorator_args.append(f'response_class={_FASTAPI_RESPONSE_TYPE}')
        elif op['return_type'] != 'None':
            decorator_args.append(f'response_model={op["return_type"]}')
        if op['status_code'] != 200:
            decorator_args.append(f'status_code={_status_const(op["status_code"])}')
        responses_kwarg = _render_responses_kwarg(
            op['error_responses'],
            op['status_code'],
            op['success_examples'],
            op['success_example'],
            op['success_media_type'],
            op['success_schema'],
        )
        if responses_kwarg:
            decorator_args.append(responses_kwarg)

        fn_params = _router_params(op, ctrl_annotation)
        call = _call_args(op)

        lines += ['', '', f'@router.{method_fn}({", ".join(decorator_args)})']
        lines += _render_def('', op['func_name'], fn_params, op['return_type'], ':')
        lines.append(f'    return await ctrl.{op["func_name"]}({call})')

    lines.append('')
    return '\n'.join(lines)


def generate_generated_init(module: str) -> str:
    """Deliberately empty — do not re-export `router` here.

    `controller.py` imports `generated.controller_base` (the ABC), and any
    submodule import forces Python to run this package's `__init__.py` first.
    If it re-exported `router`, that would import `router.py`, which imports
    `get_controller` back from `controller.py` — which is still mid-import at
    that point (we're on its very first import line), so `get_controller`
    isn't defined yet: a circular import. Consumers import the router
    straight from `generated.router` instead.
    """
    return _AUTOGEN + '\n'


def generate_stub(module: str, ops: list[dict[str, Any]], pkg: str) -> str:
    pascal = _to_pascal(module)
    schemas = _collect_schema_refs(ops)

    # `override` is always needed, since every stub implements the ABC; the
    # rest depends on what the signatures ended up containing.
    typing_names = sorted({'override', *_needed_type_names(ops, 'typing')})
    typing_import = f'from typing import {", ".join(typing_names)}'
    fastapi_names = ['Depends', *([_FASTAPI_RESPONSE_TYPE] if any(op['success_media_type'] for op in ops) else [])]
    third_party = [
        f'from fastapi import {", ".join(fastapi_names)}',
        'from sqlalchemy.ext.asyncio import AsyncSession',
        *_type_imports(ops, 'pydantic'),
    ]
    third_party.sort()
    first_party = ['from app.core.database.session import get_session']
    first_party.extend(_first_party_type_imports(ops))
    first_party.append(f'from {pkg}.generated.controller_base import Abstract{pascal}Controller')
    if schemas:
        first_party.append(f'from {pkg}.schemas import {", ".join(sorted(schemas))}')
    first_party.sort()

    lines: list[str] = [
        typing_import,
        '',
        *third_party,
        '',
        *first_party,
        '',
        '',
        f'class {pascal}Controller(Abstract{pascal}Controller):',
        '    def __init__(self, session: AsyncSession) -> None:',
        '        self._session = session',
    ]

    for op in ops:
        sig = _abc_params(op)
        params = f'self, {sig}' if sig else 'self'
        lines += ['', '    @override']
        lines += _render_def('    ', op['func_name'], params, op['return_type'], ':')
        lines.append('        raise NotImplementedError')

    lines += [
        '',
        '',
        # `scope='function'`: at the default scope the commit runs after the response is sent.
        f"def get_controller(session: AsyncSession = Depends(get_session, scope='function')) -> {pascal}Controller:",
        f'    return {pascal}Controller(session)',
        '',
    ]
    return '\n'.join(lines)



def _load_spec(spec_path: Path) -> dict[str, Any]:
    if spec_path.suffix in ('.yaml', '.yml'):
        if yaml is None:
            print('Error: PyYAML is required for YAML specs — run: pip install pyyaml', file=sys.stderr)
            sys.exit(1)
        return yaml.safe_load(spec_path.read_text())
    return json.loads(spec_path.read_text())


def _ruff_format(*paths: Path) -> None:
    # Defer to the real formatter instead of reimplementing its wrapping rules
    # here, which would drift from it.
    try:
        subprocess.run(
            [sys.executable, '-m', 'ruff', 'format', '--quiet', *(str(p) for p in paths)],
            check=True,
        )
    except FileNotFoundError:
        print('Warning: ruff not found — generated files were not formatted.', file=sys.stderr)
    except subprocess.CalledProcessError as exc:
        print(f'Warning: ruff format failed on generated files: {exc}', file=sys.stderr)


def main() -> None:
    parser = argparse.ArgumentParser(
        description='Generate controller base classes and routers from an OpenAPI spec (module-first layout)'
    )
    parser.add_argument('spec', help='Path to OpenAPI spec (.yaml, .yml, or .json)')
    parser.add_argument('--stubs', action='store_true', help='Also generate controller stubs')
    parser.add_argument('--force', action='store_true', help='Overwrite existing controller stubs')
    parser.add_argument('--tag', help='Only process this tag')
    parser.add_argument('--app-dir', default='app', help='App package name (default: app)')
    parser.add_argument('--modules-dir', default='modules', help='Modules package under the app (default: modules)')
    args = parser.parse_args()

    spec_path = Path(args.spec)
    if not spec_path.exists():
        print(f'Error: spec not found: {spec_path}', file=sys.stderr)
        sys.exit(1)

    spec = _load_spec(spec_path)
    groups = _parse_operations(spec)

    if args.tag:
        target = _normalise_module(args.tag)
        if target not in groups:
            available = sorted(g['tag'] for g in groups.values())
            print(f'Error: tag "{args.tag}" not found in spec. Available: {available}', file=sys.stderr)
            sys.exit(1)
        groups = {target: groups[target]}

    modules_root = Path(args.app_dir) / args.modules_dir
    modules_root.mkdir(parents=True, exist_ok=True)
    modules_init = modules_root / '__init__.py'
    if not modules_init.exists():
        modules_init.write_text('')

    app_pkg_root = f'{args.app_dir}.{args.modules_dir}'
    # The tenant gate exists only when the project was generated multi-tenant.
    multi_tenant = (Path(args.app_dir) / 'core' / 'tenancy.py').exists()

    for module, data in groups.items():
        ops = _sort_ops(data['ops'])
        pkg = f'{app_pkg_root}.{module}'
        module_dir = modules_root / module
        module_dir.mkdir(parents=True, exist_ok=True)

        # The package `__init__` stays empty: the router is imported through
        # `generated`, so there is no partially-initialised-module cycle.
        module_init = module_dir / '__init__.py'
        if not module_init.exists():
            module_init.write_text('')

        # Wipe and rebuild so renamed or removed tags leave no orphans.
        generated_dir = module_dir / 'generated'
        if generated_dir.exists():
            shutil.rmtree(generated_dir)
        generated_dir.mkdir(parents=True)

        (generated_dir / 'controller_base.py').write_text(generate_base(module, ops, pkg))
        print(f'Generated: {generated_dir / "controller_base.py"}')

        (generated_dir / 'router.py').write_text(generate_router(module, ops, pkg, multi_tenant))
        print(f'Generated: {generated_dir / "router.py"}')

        (generated_dir / '__init__.py').write_text(generate_generated_init(module))
        print(f'Generated: {generated_dir / "__init__.py"}')

        # The generators join lines with fixed strings, so a long decorator
        # call comes out as one line; `ruff format` wraps it to match.
        _ruff_format(generated_dir / 'controller_base.py', generated_dir / 'router.py')

        if args.stubs:
            stub_file = module_dir / 'controller.py'
            if stub_file.exists() and not args.force:
                print(f'Skipped:   {stub_file} (exists — use --force to overwrite)')
            else:
                existed = stub_file.exists()
                stub_file.write_text(generate_stub(module, ops, pkg))
                _ruff_format(stub_file)
                print(f'{"Overwrote" if existed else "Generated"}: {stub_file}')


if __name__ == '__main__':
    main()
