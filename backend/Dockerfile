FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /bin/uv
WORKDIR /app/backend
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project
RUN uv run playwright install --with-deps chromium
COPY . .
RUN uv sync --frozen
CMD ["sh", "-c", "uv run alembic upgrade head && uv run python -m jobhunt.seed && exec uv run uvicorn jobhunt.main:app --host 0.0.0.0 --port 8000"]
