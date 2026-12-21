.PHONY: sync test lint schema build

# Includes Seizu's plugin API, from the commit in SEIZU_REF or SEIZU_SRC.
sync:
	uv sync --frozen
	scripts/fetch-seizu.sh

test: sync
	uv run --frozen --no-sync pytest

lint: sync
	uv run --frozen --no-sync pre-commit run --all-files

schema: sync
	uv run --frozen --no-sync python scripts/generate_schema.py

build:
	uv build
