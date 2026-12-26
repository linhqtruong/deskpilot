VENV := .venv
PY := $(VENV)/bin/python

.PHONY: setup test lint typecheck smoke suite-proof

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

suite-proof:
	$(PY) -m evals.tasks.oracle --out evals/results/stage4a-oracle-proof --proof-json evals/tasks/oracle_proof.json
	$(PY) -m evals.tasks.manifest --verify evals/tasks/manifest.json
.PHONY: app
app:
	bash tools/build_app.sh

.PHONY: figures
figures:
	cd figures && $(CURDIR)/$(PY) build_data.py && for f in fig*.py; do $(CURDIR)/$(PY) $$f; done

.PHONY: export-verify
export-verify:
	$(PY) tools/build_export.py --verify
