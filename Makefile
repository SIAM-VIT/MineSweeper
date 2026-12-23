PYTHON ?= python3
VENV := .venv
BIN := $(VENV)/bin

.PHONY: setup lint format typecheck test check

setup:
	$(PYTHON) -m venv $(VENV)
	$(BIN)/pip install -e ".[dev]"

lint:
	$(BIN)/ruff check .
	$(BIN)/ruff format --check .

format:
	$(BIN)/ruff format .
	$(BIN)/ruff check --fix .

typecheck:
	$(BIN)/mypy

test:
	$(BIN)/pytest

check: lint typecheck test
