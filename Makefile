# Backend port: UVICORN_PORT from the environment, else from .env, else 8427 (8000 is used by
# another local project). Exported so uvicorn and the frontend's dev proxy see the same value.
UVICORN_PORT ?= $(or $(shell sed -n 's/^UVICORN_PORT=\([0-9][0-9]*\).*/\1/p' .env 2>/dev/null),8427)
export UVICORN_PORT
# Frontend port: FRONTEND_PORT from the environment, else from .env, else 5180 (vite.config.ts
# reads it). Lets a second checkout (e.g. a git worktree) run beside this one on its own port.
FRONTEND_PORT ?= $(or $(shell sed -n 's/^FRONTEND_PORT=\([0-9][0-9]*\).*/\1/p' .env 2>/dev/null),5180)
export FRONTEND_PORT
.PHONY: setup migrate seed discover scrape resume import dev backend frontend test lint fmt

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

# make resume RUN=123  -> continue an interrupted/failed run with the companies it hadn't finished
resume:
	$(BACKEND) python -m jobhunt.scrape --resume $(RUN)

# make import COMPANY="Tata 1mg" FILES=~/Downloads/1mg.har
import:
	$(BACKEND) python -m jobhunt.manual_import --company "$(COMPANY)" $(FILES)

backend:
	$(BACKEND) uvicorn jobhunt.main:app --reload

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
