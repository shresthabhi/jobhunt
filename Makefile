# 8000 is used by another local project
BACKEND_PORT ?= 8010
.PHONY: setup migrate seed discover scrape dev backend frontend test lint fmt

BACKEND := cd backend && uv run

setup:
	cd backend && uv sync
	cd backend && uv run playwright install chromium
	cd frontend && npm install
	[ -f .env ] || cp .env.example .env
	mkdir -p data/discovery data/jobs data/cache
	$(MAKE) migrate seed

migrate:
	$(BACKEND) alembic upgrade head

seed:
	$(BACKEND) python -m jobhunt.seed

discover:
	$(BACKEND) python -m jobhunt.discover $(ARGS)

scrape:
	$(BACKEND) python -m jobhunt.scrape $(ARGS)

backend:
	$(BACKEND) uvicorn jobhunt.main:app --reload --port $(BACKEND_PORT)

frontend:
	cd frontend && npm run dev

dev:
	$(MAKE) -j2 backend frontend

test:
	$(BACKEND) pytest
	cd frontend && npm run build

lint:
	$(BACKEND) ruff check .
	$(BACKEND) ruff format --check .

fmt:
	$(BACKEND) ruff check --fix .
	$(BACKEND) ruff format .
