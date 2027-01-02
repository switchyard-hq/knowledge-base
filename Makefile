# knowledge-base developer commands. `make help` lists them.
# Needs uv and a POSIX shell: on Windows, Git Bash or WSL.

SHELL := sh
UV    ?= uv

# ---- Settings: override on the command line --------------------------------

# The image's name, and the most it may weigh, in MB: the search model and
# its libraries are most of it.
IMAGE        ?= knowledge-base
IMAGE_MAX_MB ?= 700
# The load test's rate, in questions a second, and the length of each of its two parts.
LOAD_RATE    ?= 10
LOAD_SECONDS ?= 25
# The canonical contracts this service's copies must match.
CONTRACTS_URL ?= https://raw.githubusercontent.com/switchyard-hq/switchyard-platform/main/contracts
CONTRACTS      = http/team-manager-internal.v1.yaml http/llm-gateway-internal.v1.yaml \
	http/knowledge-base-internal.v1.yaml

.PHONY: help all install fmt lint docs check-contracts docker test test-e2e test-load test-all cover clean

# ---- Everyday ---------------------------------------------------------------

help: ## List the targets.
	@grep -E '^[a-z0-9-]+:.*## ' $(MAKEFILE_LIST) | sed 's/:.*## /\t/'

all: clean install lint test ## Everything a PR needs, no Docker.

# ---- Code -------------------------------------------------------------------

install: ## Install the locked dependencies into .venv.
	$(UV) sync --locked

fmt: ## Format the code.
	$(UV) run ruff format .
	$(UV) run ruff check --fix .

lint: ## Run every linter, the formatter's check and the type checker, tests included.
	$(UV) run ruff format --check .
	$(UV) run ruff check .
	$(UV) run mypy

docs: ## Generate api/openapi/knowledge-base.json from the routes.
	$(UV) run python scripts/write_openapi.py

check-contracts: ## Check resources/contracts matches the canonical contracts in the switchyard-platform repo.
	@for contract in $(CONTRACTS); do \
		canonical=$$(curl -fsS --retry 3 --retry-all-errors "$(CONTRACTS_URL)/$$contract") \
			|| { echo "could not download switchyard-platform's contracts/$$contract"; exit 1; }; \
		printf '%s\n' "$$canonical" | diff -u - "resources/contracts/$$contract" \
			|| { echo "resources/contracts/$$contract differs from switchyard-platform's contracts/$$contract"; exit 1; }; \
	done; echo "contracts match"

# ---- Build ------------------------------------------------------------------

docker: ## Build the image; fail if it is over IMAGE_MAX_MB.
	docker build -t $(IMAGE) .
	@size=$$(docker image inspect $(IMAGE) --format '{{.Size}}'); \
	echo "image $(IMAGE): $$((size / 1000000)) MB (budget $(IMAGE_MAX_MB) MB)"; \
	test $$size -le $$(($(IMAGE_MAX_MB) * 1000000))

# ---- Tests ------------------------------------------------------------------

test: ## Unit tests; coverage data in coverage/unit.
	@mkdir -p coverage
	$(UV) run coverage run --data-file=coverage/unit -m pytest tests/unit

test-e2e: ## End-to-end spec (needs Docker): the real service over PostgreSQL, Qdrant and an S3 and SQS emulator; coverage data in coverage/e2e.
	@mkdir -p coverage
	$(UV) run coverage run --data-file=coverage/e2e -m pytest -m "not load" tests/e2e

test-load: ## Load test (needs Docker): LOAD_RATE questions a second for LOAD_SECONDS, alone and while files are processed.
	LOAD_RATE=$(LOAD_RATE) LOAD_SECONDS=$(LOAD_SECONDS) $(UV) run pytest -m load --capture=no tests/e2e/test_load.py

test-all: ## Both suites side by side.
	$(MAKE) -j2 test test-e2e

cover: ## Merge the coverage data; fail under 90 percent.
	$(UV) run coverage combine --keep --data-file=coverage/all $(wildcard coverage/unit coverage/e2e)
	$(UV) run coverage xml --data-file=coverage/all -o coverage/coverage.xml
	$(UV) run coverage report --data-file=coverage/all

clean: ## Remove coverage output and tool caches.
	rm -rf coverage .mypy_cache .pytest_cache .ruff_cache
