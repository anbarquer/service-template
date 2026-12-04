from collections.abc import Mapping
from http import HTTPStatus
from typing import Any

from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict


class ProblemDetail(BaseModel):
    """RFC 9457 Problem Details: the shape every error handler returns."""

    model_config = ConfigDict(
        json_schema_extra={
            'example': {
                'type': 'about:blank',
                'title': 'Not Found',
                'status': 404,
                'detail': 'Resource not found',
                'instance': '/healthcheck/',
            }
        }
    )

    type: str = 'about:blank'
    title: str
    status: int
    detail: str | None = None
    instance: str | None = None


class ValidationErrorItem(BaseModel):
    loc: list[str | int]
    msg: str
    type: str


class ValidationProblemDetail(ProblemDetail):
    """`ProblemDetail` extended with the per-field validation errors of a 422."""

    model_config = ConfigDict(
        json_schema_extra={
            'example': {
                'type': 'about:blank',
                'title': 'Unprocessable Content',
                'status': 422,
                'detail': 'Request validation failed',
                'instance': '/items/',
                'errors': [{'loc': ['query', 'size'], 'msg': 'Input should be a valid integer', 'type': 'int_parsing'}],
            }
        }
    )

    errors: list[ValidationErrorItem]


class ProblemDetailResponse(JSONResponse):
    """RFC 9457 Problem Details response, with the media type the spec requires."""

    media_type = 'application/problem+json'

    def init_headers(self, headers: Mapping[str, str] | None = None) -> None:
        """Drop any forwarded `content-type`/`content-length` so the base class recomputes both."""
        # A forwarded request `content-length` does not describe this body, and
        # hangs clients that read exactly that many bytes.
        if headers is not None:
            headers = {
                key: value for key, value in headers.items() if key.lower() not in ('content-type', 'content-length')
            }
        super().init_headers(headers)


def problem_detail(
    *,
    status: int,
    detail: str | None = None,
    type_uri: str = 'about:blank',
    instance: str | None = None,
    headers: Mapping[str, str] | None = None,
    **extensions: object,
) -> ProblemDetailResponse:
    # With `about:blank`, RFC 9457 makes the title the HTTP reason phrase.
    try:
        title: str = HTTPStatus(status).phrase
    except ValueError:
        title = 'Unknown Error'

    body: dict[str, object] = {'type': type_uri, 'title': title, 'status': status}
    if detail is not None:
        body['detail'] = detail
    if instance is not None:
        body['instance'] = instance
    body.update(extensions)
    return ProblemDetailResponse(status_code=status, content=body, headers=headers)


def resolve_error_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Return a self-contained JSON Schema for `model`, safe to embed in OpenAPI."""
    # A `#/$defs/` ref would resolve against the OpenAPI root, where no `$defs`
    # exists, so every one is inlined.
    schema: dict[str, Any] = model.model_json_schema()
    defs: dict[str, Any] = schema.pop('$defs', {})

    def _inline(node: object) -> object:
        if isinstance(node, dict):
            ref: object = node.get('$ref')
            if isinstance(ref, str) and ref.startswith('#/$defs/'):
                return _inline(defs[ref.removeprefix('#/$defs/')])
            return {key: _inline(value) for key, value in node.items()}
        if isinstance(node, list):
            return [_inline(item) for item in node]
        return node

    resolved: object = _inline(schema)
    assert isinstance(resolved, dict)  # noqa: S101 -- narrows for the type checker
    return resolved
