# Standard project recipes

default: check

# Run linting, type checking, and tests
check: lint typecheck test

# Run type checking with ty
typecheck:
    uv run ty check

# Run linting and formatting checks with ruff
lint:
    uv run ruff check .
    uv run ruff format --check .

# Format Python and Markdown files
fmt:
    uv run ruff format .
    uv run ruff check --fix .
    deno fmt README.md

# Run the integration test suite
test:
    uv run pytest -v

# Run the PoC test suite with verbose output
run:
    uv run pytest -vv
