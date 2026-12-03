SHELL := /bin/bash
PY    := python

.PHONY: help install test lint legacy state map package docker-build docker-legacy clean clean-outputs

help:
	@echo "Targets:"
	@echo "  install        pip install -r requirements-dev.txt && pip install -e ."
	@echo "  test           run pytest"
	@echo "  lint           ruff check + black --check"
	@echo "  legacy         run pipeline in legacy (v0.1) mode"
	@echo "  state          run pipeline in state (corrected) mode"
	@echo "  map            build standalone HTML web map from latest state run"
	@echo "  package        package latest run into release artifacts"
	@echo "  docker-build   build Docker image"
	@echo "  docker-legacy  run legacy pipeline inside Docker"
	@echo "  clean-outputs  remove outputs/ reports/ release/"

install:
	$(PY) -m pip install --upgrade pip
	$(PY) -m pip install -r requirements-dev.txt
	$(PY) -m pip install -e .

test:
	$(PY) -m pytest -q

lint:
	ruff check . || true
	black --check . || true

legacy:
	$(PY) -m nowri run --mode legacy

state:
	$(PY) -m nowri run --mode state

# Picks the most recent state run dir; requires webmap patch (see below)
map:
	@RUN_DIR=$$(ls -dt outputs/state_* 2>/dev/null | head -n1); \
	if [ -z "$$RUN_DIR" ]; then echo "No state run found. Run 'make state' first."; exit 1; fi; \
	$(PY) -m nowri.webmap "$$RUN_DIR" reports/webmap.html; \
	echo "Wrote reports/webmap.html"

package:
	@RUN_DIR=$$(ls -dt outputs/* 2>/dev/null | head -n1); \
	$(PY) -m nowri package --run-dir "$$RUN_DIR"

docker-build:
	docker build -t nowri:latest .

docker-legacy: docker-build
	docker run --rm -v "$$PWD/data:/app/data" -v "$$PWD/outputs:/app/outputs" nowri:latest

clean-outputs:
	rm -rf outputs/ reports/ release/
