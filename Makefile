# Common tasks. Run `make help` for the list.
API := api
VENV := $(API)/.venv/bin

.PHONY: help install lint typecheck security test check web lock

help:
	@grep -E '^[a-z-]+:.*?## ' $(MAKEFILE_LIST) | awk -F':.*?## ' '{printf "  %-10s %s\n", $$1, $$2}'

install: ## Install locked API and web dependencies
	$(VENV)/pip install --require-hashes -r $(API)/requirements.txt
	$(VENV)/pip install --require-hashes -r $(API)/requirements-dev.txt
	cd web && npm ci

lint: ## Lint the API
	cd $(API) && .venv/bin/ruff check platform_api tests

typecheck: ## Type-check the API and web app
	cd $(API) && .venv/bin/mypy platform_api
	cd web && npm run typecheck

security: ## Static analysis and dependency audits
	cd $(API) && .venv/bin/bandit -q -r platform_api -ll
	cd $(API) && .venv/bin/pip-audit -r requirements.txt --require-hashes --disable-pip
	cd web && npm audit --audit-level=high

test: ## Run API tests with the coverage gate
	cd $(API) && .venv/bin/python -m pytest --cov --cov-fail-under=80

check: lint typecheck security test ## Everything CI runs

lock: ## Re-lock Python dependencies after editing requirements*.in
	cd $(API) && uv pip compile requirements.in --universal --python-version 3.10 --generate-hashes -o requirements.txt
	cd $(API) && uv pip compile requirements-dev.in --universal --python-version 3.10 --generate-hashes -o requirements-dev.txt
