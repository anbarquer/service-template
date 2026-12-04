.PHONY: clean clean-build clean-pyc clean-test coverage format generate generate-all help install lint logs migrate migration start stop test test-ci test-contract test-contract-e2e test-imports typecheck

ifeq (logs,$(firstword $(MAKECMDGOALS)))
  LOG_SERVICE := $(wordlist 2,$(words $(MAKECMDGOALS)),$(MAKECMDGOALS))
  $(eval .PHONY: $(LOG_SERVICE))
  $(eval $(LOG_SERVICE):;@:)
endif

define PRINT_HELP_PYSCRIPT
import re, sys

for line in sys.stdin:
	match = re.match(r'^([a-zA-Z0-9_-]+):.*?## (.*)$$', line)
	if match:
		target, help = match.groups()
		print("* %-30s %s" % (target, help))
endef
export PRINT_HELP_PYSCRIPT

PYTHON := $(shell command -v python 2>/dev/null || command -v python3)
COMPOSE := docker compose -f docker/docker-compose.yml --project-directory . --env-file environment/local
DOCKER := docker
SHELL := /bin/bash
PACKAGE_MANAGER := uv
SCHEMATHESIS_URL ?= http://localhost:8000/openapi.json
CI_IMAGE ?= {{ cookiecutter.project_slug.replace('_', '-') }}-ci
CI_NETWORK ?= $(shell basename $(CURDIR))_default
.DEFAULT_GOAL := help

clean: clean-build clean-pyc clean-test ## Remove all build, test, coverage and Python artifacts

clean-build: ## Remove build artifacts
	rm -fr build/ dist/ .eggs/
	find . -name '*.egg-info' -exec rm -fr {} +
	find . -name '*.egg' -exec rm -f {} +

clean-pyc: ## Remove Python file artifacts
	find . -name '*.pyc' -exec rm -f {} +
	find . -name '*.pyo' -exec rm -f {} +
	find . -name '*~' -exec rm -f {} +
	find . -name '__pycache__' -exec rm -fr {} +

clean-test: ## Remove test and coverage artifacts
	rm -fr .coverage htmlcov .pytest_cache .ruff_cache .import_linter_cache .hypothesis .schemathesis

coverage: generate-all  ## Run tests with coverage (needs `make start`)
	@$(PACKAGE_MANAGER) run pytest -m 'not contract' --reuse-db --cov=app --cov-report=term-missing --cov-fail-under=80

format:  ## Format code
	@$(PACKAGE_MANAGER) run ruff format .

generate:  ## Generate one module's code from openapi.yaml (MODULE=<tag>)
ifndef MODULE
	$(error MODULE is not set. Usage: make generate MODULE=<module-name>)
endif
	@$(PACKAGE_MANAGER) run python scripts/generate.py openapi.yaml --stubs --tag $(MODULE)

generate-all:  ## Regenerate every module's generated/ from openapi.yaml (leaves controllers alone)
	@$(PACKAGE_MANAGER) run python scripts/generate.py openapi.yaml --stubs

help:
	@$(PYTHON) -c "$$PRINT_HELP_PYSCRIPT" < $(MAKEFILE_LIST)

install:  ## Install all dependencies and generate the spec-first code
	@$(PACKAGE_MANAGER) sync --all-groups
	@$(MAKE) generate-all

lint:  ## Analyze code with ruff
	@$(PACKAGE_MANAGER) run ruff check --fix .

migrate:  ## Apply pending migrations{% if cookiecutter.use_multi_tenant == 'yes' %} to every tenant database{% endif %}
	@$(COMPOSE) run --rm migrate

migration:  ## Autogenerate a revision from the models (MESSAGE=<what changed>), then review it
ifndef MESSAGE
	$(error MESSAGE is not set. Usage: make migration MESSAGE="create invoices schema")
endif
	@FASTAPI_ENVIRONMENT_FILE=environment/local $(PACKAGE_MANAGER) run alembic revision --autogenerate -m "$(MESSAGE)"

logs:  ## Tail logs for a compose service by name
ifeq ($(strip $(LOG_SERVICE)),)
	$(error Usage: make logs <service>, e.g. make logs app)
endif
	@$(COMPOSE) logs -f $(LOG_SERVICE)

start: generate-all  ## Start the project using docker compose
	@$(COMPOSE) up --build -d

stop:  ## Stop the project using docker compose
	@$(COMPOSE) down

test: generate-all  ## Run tests with pytest (needs `make start`)
	@$(PACKAGE_MANAGER) run pytest -m 'not contract' --reuse-db -vvv

test-ci: start  ## Run the full quality gate inside the ci image, against the compose database
	@$(DOCKER) build --target ci -t $(CI_IMAGE) -f docker/app/Dockerfile .
	@$(DOCKER) run --rm --network $(CI_NETWORK) -v $(CURDIR)/environment:/build/environment:ro -e DB_HOST=db $(CI_IMAGE)

test-contract: generate-all  ## Enforce the OpenAPI contract in-process (needs `make start`)
	@$(PACKAGE_MANAGER) run pytest -m contract --reuse-db -v

test-contract-e2e: start  ## Full schemathesis sweep against the running stack
	@$(PACKAGE_MANAGER) run schemathesis run --wait-for-schema 30 $(SCHEMATHESIS_URL)

test-imports: generate-all  ## Enforce domain isolation
	@$(PACKAGE_MANAGER) run lint-imports

typecheck: generate-all  ## Type checking with ty
	@$(PACKAGE_MANAGER) run ty check
{%- if cookiecutter.use_multi_tenant == 'yes' %}

verify-tenant-schemas:  ## Check every tenant database is stamped at the migration chain's head
	@FASTAPI_ENVIRONMENT_FILE=environment/local $(PACKAGE_MANAGER) run python -m scripts.migrate_tenants --check-only
{%- endif %}
