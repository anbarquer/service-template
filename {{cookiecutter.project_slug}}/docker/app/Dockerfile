{%- set migrate_command = 'python -m scripts.migrate_tenants' if cookiecutter.use_multi_tenant == 'yes' else 'alembic upgrade head' -%}
# ---- Builder: install locked deps and generate the spec-first code ----
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS builder

ENV UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /build

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev

COPY . .

# generated/ is gitignored: always derived from openapi.yaml, never committed.
RUN uv run --with pyyaml==6.0.3 --with ruff==0.16.3 --no-project python scripts/generate.py --stubs openapi.yaml

# ---- CI: builder + dev dependencies + make, to run the quality gate in a pipeline ----
FROM builder AS ci

RUN apt-get update \
    && apt-get install -y --no-install-recommends make ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# --no-install-project: README.md is not in the build context, and hatchling
# validates `readme` when installing the project itself.
RUN uv sync --frozen --no-install-project

ENV UV_NO_SYNC=1 \
    FASTAPI_ENVIRONMENT_FILE=environment/ci

# The suite needs a reachable PostgreSQL: `make test-ci` joins the Compose
# network and overrides DB_HOST, since env vars win over the env file.
CMD ["make", "lint", "typecheck", "coverage", "test-imports", "test-contract"]

# ---- Runtime: main dependencies + generated code only ----
FROM python:3.12-slim-bookworm AS runtime

ARG APP_UID=1000
ARG APP_GID=1000

ENV APP_HOME=/code \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:${PATH}"

RUN apt-get update \
    && apt-get install -y --no-install-recommends --only-upgrade ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --gid ${APP_GID} appuser \
    && useradd --uid ${APP_UID} --gid appuser --no-create-home --shell /usr/sbin/nologin appuser

WORKDIR ${APP_HOME}

COPY --from=builder --chown=appuser:appuser /opt/venv /opt/venv
COPY --from=builder --chown=appuser:appuser /build/app ${APP_HOME}/app
# app/core/config.py reads the version from it at runtime.
COPY --from=builder --chown=appuser:appuser /build/pyproject.toml ${APP_HOME}/pyproject.toml
# Applying the chain is a deployment step, so the migration runner ships with the app.
COPY --from=builder --chown=appuser:appuser /build/alembic.ini ${APP_HOME}/alembic.ini
COPY --from=builder --chown=appuser:appuser /build/migrations ${APP_HOME}/migrations
{%- if cookiecutter.use_multi_tenant == 'yes' %}
COPY --from=builder --chown=appuser:appuser /build/scripts/__init__.py ${APP_HOME}/scripts/__init__.py
COPY --from=builder --chown=appuser:appuser /build/scripts/migrate_tenants.py ${APP_HOME}/scripts/migrate_tenants.py
{%- endif %}

USER appuser

EXPOSE 8000

# Exec form: the server is PID 1 and receives SIGTERM directly. Workers come
# from WEB_CONCURRENCY; the DB pool is per process, so scale with replicas first.
CMD ["fastapi", "run", "app/main.py", "--host", "0.0.0.0", "--port", "8000"]

# ---- Deployed flavors ship their environment file: a missing one is silently ignored ----
FROM runtime AS development

COPY --from=builder --chown=appuser:appuser /build/environment/development ${APP_HOME}/environment/development
ENV FASTAPI_ENVIRONMENT_FILE=environment/development
CMD ["/bin/bash", "-c", "{{ migrate_command }} && exec fastapi run app/main.py --host 0.0.0.0 --port 8000"]

FROM runtime AS production

COPY --from=builder --chown=appuser:appuser /build/environment/production ${APP_HOME}/environment/production
ENV FASTAPI_ENVIRONMENT_FILE=environment/production
CMD ["/bin/bash", "-c", "{{ migrate_command }} && exec fastapi run app/main.py --host 0.0.0.0 --port 8000"]

# ---- Local flavor: last, so a bare `docker build` stays local ----
FROM runtime AS local

ENV FASTAPI_ENVIRONMENT_FILE=environment/local
