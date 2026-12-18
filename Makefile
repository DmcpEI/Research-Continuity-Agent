.PHONY: help install check run demo eval test ablations

help:
	@echo "Usage:"
	@echo "  make install    Install Python (with dev tools) and frontend dependencies"
	@echo "  make check      Run what CI runs: ruff, pytest with coverage, frontend typecheck, build, tests with coverage"
	@echo "  make run        React app + API on :8000 over ./.rca via Docker Compose (builds image on first run)"
	@echo "  make demo       Public demo via Docker Compose: React app + API on :8000, sample corpus"
	@echo "  make eval       Run the generation evaluation harness (local, no Docker)"
	@echo "  make ablations  Run retrieval ablation study (local, no Docker)"
	@echo "  make test       Run the test suite (local, no Docker)"

install:
	uv sync --locked --extra dev
	cd frontend && npm ci --no-audit --no-fund

# The commands .github/workflows/ci.yml runs, in the same order.
check:
	uv run ruff check .
	uv run ruff format --check .
	uv run pytest -v --tb=short --cov --cov-report=term --cov-report=xml --cov-report=html
	cd frontend && npm run typecheck && npm run build && npm run coverage
	bash scripts/check_dist.sh

run:
	docker compose up --build rca

demo:
	docker compose up --build demo

eval:
	uv run python eval/harness.py

ablations:
	uv run python eval/run_ablations.py

test:
	uv run pytest
