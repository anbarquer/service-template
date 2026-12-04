import os
import tomllib
from functools import lru_cache
from pathlib import Path
from typing import Annotated, {% if cookiecutter.use_multi_tenant == 'yes' %}Any, {% endif %}Final, Literal, Self
from urllib.parse import quote_plus

from pydantic import Field, SecretStr, {% if cookiecutter.use_multi_tenant == 'yes' %}field_validator, {% endif %}model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
{%- if cookiecutter.use_multi_tenant == 'yes' %}

from app.core.tenancy import TenantSettings
{%- endif %}


def _read_project_version() -> str:
    # app/core/config.py -> project root; the runtime image copies pyproject.toml there too.
    pyproject: Path = Path(__file__).resolve().parents[2] / 'pyproject.toml'
    try:
        with pyproject.open('rb') as fp:
            return tomllib.load(fp).get('project', {}).get('version', '0.0.0')
    except OSError:
        return '0.0.0'


_DEPLOYED_ENVIRONMENTS: Final[frozenset[str]] = frozenset({'development', 'production'})
_ENCRYPTED_DB_SSL_MODES: Final[frozenset[str]] = frozenset({'require', 'verify-ca', 'verify-full'})


class Settings(BaseSettings):
    # Every label names a file under `environment/`, so an unknown one fails at
    # startup instead of silently loading whatever the default file holds.
    ENVIRONMENT: Literal['ci', 'local', 'development', 'production'] = 'local'
    # Off unless a file says otherwise: a missing value must never publish the schema.
    EXPOSE_DOCS: bool = False
    API_VERSION: str = _read_project_version()
    PROJECT_NAME: str = '{{ cookiecutter.project_slug }}'
    PROJECT_DESCRIPTION: str = '{{ cookiecutter.project_short_description }}'
    LOG_LEVEL: str = 'INFO'
    CORS_ALLOWED_ORIGINS: list[str] = ['*']
    GZIP_MINIMUM_SIZE: int = 1_024
    GZIP_COMPRESS_LEVEL: Annotated[int, Field(ge=1, le=9)] = 6
    DB_HOST: str = 'localhost'
    DB_PORT: int = 5432
    DB_USERNAME: str = '{{ cookiecutter.project_slug }}'
    DB_PASSWORD: SecretStr = SecretStr('{{ cookiecutter.project_slug }}')
    DB_NAME: str = '{{ cookiecutter.project_slug }}'
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 10
    DB_POOL_TIMEOUT: float = 30.0
    # Empty keeps asyncpg's `prefer`: it retries without SSL after an SSL
    # failure, which hides the real error; `require` never retries.
    DB_SSL: Literal['', 'disable', 'allow', 'prefer', 'require', 'verify-ca', 'verify-full'] = ''
{%- if cookiecutter.use_sentry == 'yes' %}
    # Empty leaves error reporting off; traces are sampled at this rate, errors always sent.
    SENTRY_DSN: str = ''
    SENTRY_TRACES_SAMPLE_RATE: Annotated[float, Field(ge=0, le=1)] = 0.0
    # Local Spotlight viewer's stream URL (docker compose `spotlight`); works without a DSN.
    SENTRY_SPOTLIGHT: str = ''
{%- endif %}
{%- if cookiecutter.use_multi_tenant == 'yes' %}
    TENANTS: list[TenantSettings] = []
{%- endif %}
{%- if cookiecutter.use_taskiq == 'yes' %}
    REDIS_URL: str = 'redis://localhost:6379/0'
    # Local monitoring panel (docker compose `taskiq-admin`); empty leaves it off.
    TASKIQ_ADMIN_URL: str = ''
    TASKIQ_ADMIN_API_TOKEN: SecretStr = SecretStr('')
{%- endif %}
{%- if cookiecutter.use_multi_tenant == 'yes' %}

    @model_validator(mode='before')
    @classmethod
    def _default_tenants(cls, data: Any) -> Any:  # noqa: ANN401 -- pydantic's before-validator input shape
        # Runs on the merged input (init kwargs, env, dotenv), so an explicit
        # `TENANTS` from any source always wins over this single local tenant.
        if not isinstance(data, dict) or data.get('TENANTS'):
            return data
        environment = data.get('ENVIRONMENT')
        if environment in _DEPLOYED_ENVIRONMENTS:
            raise ValueError(f'TENANTS must be set explicitly when ENVIRONMENT is {environment}')
        data['TENANTS'] = [
            {
                'id': 1,
                'codename': 'default',
                'name': '{{ cookiecutter.project_name }}',
                'host': 'localhost:8000',
                'db_name': data.get('DB_NAME', '{{ cookiecutter.project_slug }}'),
            }
        ]
        return data

    @field_validator('TENANTS')
    @classmethod
    def _tenants_are_unique(cls, tenants: list[TenantSettings]) -> list[TenantSettings]:
        for field in ('id', 'codename', 'host', 'db_name'):
            values: list[object] = [getattr(tenant, field) for tenant in tenants]
            duplicates: set[object] = {value for value in values if values.count(value) > 1}
            if duplicates:
                raise ValueError(f'Duplicate tenant {field}: {sorted(map(repr, duplicates))}')
        return tenants
{%- endif %}

    @model_validator(mode='after')
    def _deployed_environments_encrypt_the_database(self) -> Self:
        if self.ENVIRONMENT in _DEPLOYED_ENVIRONMENTS and self.DB_SSL not in _ENCRYPTED_DB_SSL_MODES:
            raise ValueError(
                f'DB_SSL must be require, verify-ca or verify-full when ENVIRONMENT is {self.ENVIRONMENT}, '
                f'got {self.DB_SSL!r}'
            )
        return self

    @property
    def database_url(self) -> str:
        return self.database_url_for(db_name=self.DB_NAME)

    def database_url_for(self, *, db_name: str) -> str:
        """Return the SQLAlchemy URL for `db_name`, carrying `DB_SSL` when it is set."""
        url: str = (
            f'postgresql+asyncpg://{quote_plus(self.DB_USERNAME)}:{quote_plus(self.DB_PASSWORD.get_secret_value())}'
            f'@{self.DB_HOST}:{self.DB_PORT}/{db_name}'
        )
        # Forwarded to asyncpg as `ssl`; a `sslmode` key would raise TypeError.
        return f'{url}?ssl={self.DB_SSL}' if self.DB_SSL else url

    model_config = SettingsConfigDict(
        env_file=os.environ.get('FASTAPI_ENVIRONMENT_FILE', 'environment/local'), extra='ignore'
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings: Settings = get_settings()
