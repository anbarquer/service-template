# API scaffolding template

Cookiecutter template for a spec-first FastAPI service.

## What you get

* FastAPI + async SQLAlchemy 2 (asyncpg) + Alembic, managed with uv (exact pins)
* Spec-first code generation from `openapi.yaml`, with contract drift tests and Schemathesis fuzzing
* RFC 9457 Problem Details errors, JSON logging, pagination helpers
* Module-first layout guarded by import-linter contracts; ruff and ty as the quality gate
* Docker image (ci, development, production, local stages) and a Compose stack
* Claude Code rules in `.claude/rules/`

## Options

| Option | Effect |
|---|---|
| `use_multi_tenant` | One database per tenant, resolved from the `Host` header; tenant migration runner |
| `use_taskiq` | Taskiq broker on Redis, plus `redis`, `worker` and `taskiq-admin` (task monitor) Compose services |
| `use_sentry` | Error reporting to Sentry, off until `SENTRY_DSN` is set |
| `use_kubernetes` | Plain Kubernetes manifests per environment (`dev`, `prod`) and `PROPOSAL.md` for production |
| `command_line_interface` | Typer CLI in `manage.py` |
| `open_source_license` | LICENSE file and SPDX id in `pyproject.toml` |

## Usage

```bash
make install-requirements
make create
```

## Credits

Inspired by [audreyr/cookiecutter-pypackage](https://github.com/audreyr/cookiecutter-pypackage).
