import ast
from typing import Any

import pytest

from scripts.generate import _parse_operations, generate_base, generate_router, generate_stub

_PKG = 'app.modules.items'


def _normalised(source: str) -> str:
    return ast.unparse(ast.parse(source))


def _spec(success_content: dict[str, Any], **extensions: object) -> dict[str, Any]:
    return {
        'openapi': '3.1.0',
        'paths': {
            '/items/': {
                'get': {
                    'tags': ['items'],
                    'operationId': 'list_items',
                    'responses': {'200': {'description': 'OK', 'content': success_content}},
                    **extensions,
                },
            },
        },
    }


@pytest.fixture
def csv_ops() -> list[dict[str, Any]]:
    return _parse_operations(_spec({'text/csv': {'schema': {'type': 'string'}}}))['items']['ops']


@pytest.fixture
def json_ops() -> list[dict[str, Any]]:
    return _parse_operations(_spec({'application/json': {'schema': {'type': 'object'}}}))['items']['ops']


def test_parse_operations_non_json_success_returns_response(csv_ops: list[dict[str, Any]]) -> None:
    (op,) = csv_ops
    assert op['return_type'] == 'Response'
    assert op['success_media_type'] == 'text/csv'


def test_parse_operations_json_success_returns_its_schema_type(json_ops: list[dict[str, Any]]) -> None:
    (op,) = json_ops
    assert op['return_type'] == 'dict[str, Any]'
    assert op['success_media_type'] is None


def test_parse_operations_rejects_an_operation_declaring_security() -> None:
    spec: dict[str, Any] = _spec({'application/json': {'schema': {'type': 'object'}}}, security=[{'HTTPBearer': []}])

    with pytest.raises(ValueError, match="'list_items' declares \\['security'\\]"):
        _parse_operations(spec)


def test_generate_router_non_json_success_documents_its_media_type(csv_ops: list[dict[str, Any]]) -> None:
    router: str = _normalised(generate_router('items', csv_ops, _PKG, multi_tenant=False))

    assert 'from fastapi import APIRouter, Depends, Response, status' in router
    assert "'/items/', operation_id='list_items', response_class=Response," in router
    assert "responses={status.HTTP_200_OK: {'content': {'text/csv': {'schema': {'type': 'string'}}}}}" in router
    assert 'response_model=' not in router
    assert ') -> Response:' in router


def test_generate_router_json_success_declares_its_response_model(json_ops: list[dict[str, Any]]) -> None:
    router: str = _normalised(generate_router('items', json_ops, _PKG, multi_tenant=False))

    assert 'from fastapi import APIRouter, Depends\n' in router
    assert "'/items/', operation_id='list_items', response_model=dict[str, Any])" in router
    assert 'responses=' not in router
    assert 'response_class' not in router


def test_generate_router_puts_the_tenant_gate_on_a_multi_tenant_router(json_ops: list[dict[str, Any]]) -> None:
    router: str = _normalised(generate_router('items', json_ops, _PKG, multi_tenant=True))

    assert 'from app.core.tenancy import resolve_tenant' in router
    assert "APIRouter(prefix='', tags=['items'], dependencies=[Depends(resolve_tenant)])" in router


def test_generate_router_has_no_tenant_gate_in_a_single_tenant_project(json_ops: list[dict[str, Any]]) -> None:
    router: str = _normalised(generate_router('items', json_ops, _PKG, multi_tenant=False))

    assert 'resolve_tenant' not in router


def test_generate_router_skips_the_gate_when_every_operation_opts_out() -> None:
    spec: dict[str, Any] = _spec({'application/json': {'schema': {'type': 'object'}}}, **{'x-skip-tenant': True})
    ops: list[dict[str, Any]] = _parse_operations(spec)['items']['ops']

    router: str = _normalised(generate_router('items', ops, _PKG, multi_tenant=True))

    assert 'resolve_tenant' not in router


def test_generate_router_rejects_a_tag_mixing_gated_and_ungated_operations() -> None:
    spec: dict[str, Any] = _spec({'application/json': {'schema': {'type': 'object'}}})
    spec['paths']['/items/ping/'] = {
        'get': {
            'tags': ['items'],
            'operationId': 'ping_items',
            'x-skip-tenant': True,
            'responses': {
                '200': {'description': 'OK', 'content': {'application/json': {'schema': {'type': 'object'}}}}
            },
        }
    }
    ops: list[dict[str, Any]] = _parse_operations(spec)['items']['ops']

    with pytest.raises(ValueError, match="tag 'items' mixes x-skip-tenant operations \\['ping_items'\\]"):
        generate_router('items', ops, _PKG, multi_tenant=True)


def test_generate_router_one_of_error_documents_every_branch_and_its_examples() -> None:
    spec: dict[str, Any] = {
        'openapi': '3.1.0',
        'paths': {
            '/items/validations/': {
                'post': {
                    'tags': ['items'],
                    'operationId': 'validate_items',
                    'responses': {
                        '202': {'description': 'Accepted'},
                        '422': {'$ref': '#/components/responses/ItemsError'},
                    },
                },
            },
        },
        'components': {
            'responses': {
                'ItemsError': {
                    'description': 'Rows failed.',
                    'content': {
                        'application/problem+json': {
                            'schema': {
                                'oneOf': [
                                    {'$ref': '#/components/schemas/ProblemDetail'},
                                    {'$ref': '#/components/schemas/ValidationProblemDetail'},
                                ]
                            },
                            'examples': {'rows': {'summary': 'Rows', 'value': {'status': 422}}},
                        }
                    },
                }
            }
        },
    }
    ops: list[dict[str, Any]] = _parse_operations(spec)['items']['ops']

    router: str = _normalised(generate_router('items', ops, _PKG, multi_tenant=False))

    assert 'from app.core.errors import ProblemDetail, ValidationProblemDetail, resolve_error_schema' in router
    assert (
        "status.HTTP_422_UNPROCESSABLE_CONTENT: {'description': 'Rows failed.', 'content': {'application/problem+json':"
        " {'schema': {'oneOf': [resolve_error_schema(ProblemDetail), resolve_error_schema(ValidationProblemDetail)]},"
        " 'examples': {'rows': {'summary': 'Rows', 'value': {'status': 422}}}}}}" in router
    )
    assert 'from app.modules.items.schemas import' not in router


def test_generate_base_declares_one_abstract_method_per_operation(json_ops: list[dict[str, Any]]) -> None:
    base: str = _normalised(generate_base('items', json_ops, _PKG))

    assert 'class AbstractItemsController(ABC):' in base
    assert '@abstractmethod\n    async def list_items(self) -> dict[str, Any]:' in base


def test_generate_base_non_json_success_imports_response(csv_ops: list[dict[str, Any]]) -> None:
    base: str = _normalised(generate_base('items', csv_ops, _PKG))

    assert 'from fastapi import Response' in base
    assert 'async def list_items(self) -> Response:' in base
    assert 'schemas import' not in base


def test_generate_stub_overrides_every_method_and_commits_before_responding(json_ops: list[dict[str, Any]]) -> None:
    stub: str = _normalised(generate_stub('items', json_ops, _PKG))

    assert '@override\n    async def list_items(self) -> dict[str, Any]:\n        raise NotImplementedError' in stub
    assert "Depends(get_session, scope='function')" in stub


def test_generate_stub_non_json_success_imports_response(csv_ops: list[dict[str, Any]]) -> None:
    stub: str = _normalised(generate_stub('items', csv_ops, _PKG))

    assert 'from fastapi import Depends, Response' in stub
    assert 'async def list_items(self) -> Response:' in stub
