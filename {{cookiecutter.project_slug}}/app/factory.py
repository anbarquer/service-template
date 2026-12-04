import contextlib
import gc
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, TypedDict

from fastapi import FastAPI, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.requests import Request
from fastapi_pagination import add_pagination
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.config import Settings, get_settings, settings
from app.core.database.session import build_engine{% if cookiecutter.use_multi_tenant == 'yes' %}, tenant_database_url{% endif %}
from app.core.errors import ProblemDetailResponse, problem_detail
from app.core.logs import JsonLogFormatter
from app.core.openapi import register_openapi
from app.core.state import AppState
from app.modules.health.exceptions import DependenciesUnavailableError
from app.modules.health.generated.router import router as health_router
{%- if cookiecutter.use_taskiq == 'yes' %}
from app.worker import broker
{%- endif %}

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine

logger = logging.getLogger(__name__)


class DocsConfig(TypedDict):
    openapi_url: str | None
    docs_url: str | None
    redoc_url: str | None


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[AppState]:
    cfg: Settings = get_settings()

    async with contextlib.AsyncExitStack() as stack:
{%- if cookiecutter.use_multi_tenant == 'yes' %}
        tenant_engines: dict[str, AsyncEngine] = {}
        for tenant in cfg.TENANTS:
            engine: AsyncEngine = build_engine(tenant_database_url(tenant.db_name))
            tenant_engines[tenant.db_name] = engine
            stack.push_async_callback(engine.dispose)
{%- else %}
        engine: AsyncEngine = build_engine(cfg.database_url)
        stack.push_async_callback(engine.dispose)
{%- endif %}
{%- if cookiecutter.use_taskiq == 'yes' %}

        # The worker process runs the broker itself; the API only enqueues.
        if not broker.is_worker_process:
            await broker.startup()
            stack.push_async_callback(broker.shutdown)
{%- endif %}

        # Everything built so far lives as long as the process; freezing it keeps
        # every full collection from rescanning it on some request's time.
        gc.collect()
        gc.freeze()
        stack.callback(gc.unfreeze)

{%- if cookiecutter.use_multi_tenant == 'yes' %}
        yield AppState(tenant_engines=tenant_engines)
{%- else %}
        yield AppState(engine=engine)
{%- endif %}


# Typed `Exception` because that is the handler signature Starlette accepts.
async def validation_exception_handler(request: Request, exc: Exception) -> ProblemDetailResponse:
    assert isinstance(exc, RequestValidationError)  # noqa: S101
    # Only loc/msg/type: pydantic's `ctx.error` can be an exception object,
    # which `json.dumps` cannot render.
    errors: list[dict[str, object]] = []
    for error in exc.errors():
        entry: dict[str, object] = {'loc': list(error['loc']), 'msg': error['msg'], 'type': error['type']}
        # A page route validates `page`/`size` twice, once per declaration.
        if entry not in errors:
            errors.append(entry)
    return problem_detail(
        status=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail='Request validation failed',
        instance=request.url.path,
        headers=request.headers,
        errors=errors,
    )


async def http_exception_handler(request: Request, exc: Exception) -> ProblemDetailResponse:
    assert isinstance(exc, StarletteHTTPException)  # noqa: S101
    return problem_detail(status=exc.status_code, detail=exc.detail, instance=request.url.path, headers=exc.headers)


async def dependencies_unavailable_handler(request: Request, exc: Exception) -> ProblemDetailResponse:
    assert isinstance(exc, DependenciesUnavailableError)  # noqa: S101
    # The failing dependencies are logged, not answered: their names are internal.
    return problem_detail(
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail='A dependency the service needs is unavailable',
        instance=request.url.path,
    )


async def generic_exception_handler(request: Request, _exc: Exception) -> ProblemDetailResponse:
    # `logger.exception` already attaches the traceback.
    logger.exception('Unhandled error on %s %s', request.method, request.url.path)
    return problem_detail(
        status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail='An unexpected error occurred',
        instance=request.url.path,
        headers=request.headers,
    )


class ApplicationFactory:
    """Assembles the API application from a `Settings`, one wiring step per method."""

    def __init__(self, *, app_settings: Settings) -> None:
        self._settings = app_settings

    def docs_config(self) -> DocsConfig:
        """Map `EXPOSE_DOCS` onto the three routes FastAPI serves the schema from."""
        if not self._settings.EXPOSE_DOCS:
            return DocsConfig(openapi_url=None, docs_url=None, redoc_url=None)
        return DocsConfig(openapi_url='/openapi.json', docs_url='/docs', redoc_url='/redoc')

    def configure_logging(self) -> None:
        """Send this package's loggers through one JSON handler, and no one else's."""
        package_logger: logging.Logger = logging.getLogger(__name__.partition('.')[0])
        # `create_app` runs more than once per process (tests), so adding
        # unconditionally would duplicate every line per extra call.
        if not any(isinstance(handler.formatter, JsonLogFormatter) for handler in package_logger.handlers):
            handler: logging.Handler = logging.StreamHandler()
            handler.setFormatter(JsonLogFormatter(module_name=self._settings.PROJECT_NAME))
            package_logger.addHandler(handler)
        package_logger.propagate = False
        package_logger.setLevel(self._settings.LOG_LEVEL)

    def init_app(self) -> FastAPI:
        return FastAPI(
            title=self._settings.PROJECT_NAME,
            description=self._settings.PROJECT_DESCRIPTION,
            version=self._settings.API_VERSION,
            lifespan=lifespan,
            **self.docs_config(),
        )

    def register_middlewares(self, fastapi_app: FastAPI) -> None:
        # Added first so it sits inside CORS, which then wraps every response.
        fastapi_app.add_middleware(
            GZipMiddleware,
            minimum_size=self._settings.GZIP_MINIMUM_SIZE,
            compresslevel=self._settings.GZIP_COMPRESS_LEVEL,
        )
        fastapi_app.add_middleware(
            CORSMiddleware,
            allow_origins=self._settings.CORS_ALLOWED_ORIGINS,
            allow_credentials=False,
            allow_methods=['*'],
            allow_headers=['*'],
        )

    def register_exception_handlers(self, fastapi_app: FastAPI) -> None:
        fastapi_app.add_exception_handler(RequestValidationError, validation_exception_handler)
        fastapi_app.add_exception_handler(StarletteHTTPException, http_exception_handler)
        fastapi_app.add_exception_handler(DependenciesUnavailableError, dependencies_unavailable_handler)
        fastapi_app.add_exception_handler(Exception, generic_exception_handler)

    def register_routers(self, fastapi_app: FastAPI) -> None:
        fastapi_app.include_router(health_router)

    def create_app(self) -> FastAPI:
        """Build the application and wire every step onto it."""
        self.configure_logging()
        fastapi_app: FastAPI = self.init_app()
        self.register_middlewares(fastapi_app)
        self.register_exception_handlers(fastapi_app)
        self.register_routers(fastapi_app)
        add_pagination(fastapi_app)
        # After pagination: its parameters must exist before the document is rewritten.
        register_openapi(fastapi_app)
        return fastapi_app


def create_app(app_settings: Settings = settings) -> FastAPI:
    return ApplicationFactory(app_settings=app_settings).create_app()
