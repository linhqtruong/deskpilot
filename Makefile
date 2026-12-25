VENV := .venv
PY := $(VENV)/bin/python

.PHONY: setup test lint typecheck smoke

setup:
	python3.12 -m venv $(VENV)
	$(VENV)/bin/pip install -e ".[dev]"

test:
	$(PY) -m pytest

lint:
	$(VENV)/bin/ruff check .
	$(VENV)/bin/ruff format --check .

typecheck:
	$(VENV)/bin/mypy src evals

smoke:
	$(PY) -m evals.harness --out evals/results/smoke
	$(PY) -m evals.summarize evals/results/smoke
.PHONY: app
app:
	bash tools/build_app.sh
