# knowledge-base developer commands. `make help` lists them.
# Needs uv and a POSIX shell: on Windows, Git Bash or WSL.

SHELL := sh
UV    ?= uv

.PHONY: help all install fmt lint test cover clean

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

# ---- Tests ------------------------------------------------------------------

test: ## Unit tests; coverage data in coverage/unit.
	@mkdir -p coverage
	$(UV) run coverage run --data-file=coverage/unit -m pytest tests/unit

cover: ## Merge the coverage data; fail under 80 percent.
	$(UV) run coverage combine --keep --data-file=coverage/all $(wildcard coverage/unit coverage/e2e)
	$(UV) run coverage xml --data-file=coverage/all -o coverage/coverage.xml
	$(UV) run coverage report --data-file=coverage/all

clean: ## Remove coverage output and tool caches.
	rm -rf coverage .mypy_cache .pytest_cache .ruff_cache
