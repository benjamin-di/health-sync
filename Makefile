.PHONY: bootstrap check lock

TEST_ARGS ?=

bootstrap:
	uv sync --locked

check:
	uv sync --locked
	.venv/bin/ruff check src tests
	.venv/bin/ruff format --check src tests
	.venv/bin/mypy src/health_sync
	uv export --frozen --no-dev --no-emit-project --no-header --quiet -o /tmp/health-sync-requirements-runtime.lock
	diff -u requirements-runtime.lock /tmp/health-sync-requirements-runtime.lock && rm -f /tmp/health-sync-requirements-runtime.lock
	.venv/bin/python -m pytest $(TEST_ARGS)

lock:
	uv lock
	uv export --frozen --no-dev --no-emit-project --no-header --quiet -o requirements-runtime.lock
