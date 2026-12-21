.PHONY: sync test lint docs contract build

# Includes Seizu's plugin API, from the commit in SEIZU_REF or SEIZU_SRC.
sync:
	uv sync --frozen
	scripts/fetch-seizu.sh

test: sync
	uv run --frozen --no-sync pytest

lint: sync
	uv run --frozen --no-sync pre-commit run --all-files

# docs/modules.md, from the registry.
docs: sync
	uv run --frozen --no-sync python scripts/generate_module_docs.py

# The registry against the cartography image it names.
contract:
	docker build --file contract/Dockerfile .

build:
	uv build
