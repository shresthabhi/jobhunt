FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /bin/uv
# Left out of the slim image: libatomic (Playwright's bundled Node needs it) and ps
# (checkpoint.py uses it to tell whether a scrape process is still alive)
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 procps && rm -rf /var/lib/apt/lists/*
WORKDIR /app/backend
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project
# --no-sync: the app's code isn't copied yet, so uv must not try to install it here
RUN uv run --no-sync playwright install --with-deps chromium
COPY . .
RUN uv sync --frozen
CMD ["sh", "-c", "uv run alembic upgrade head && uv run python -m jobhunt.seed && exec uv run uvicorn jobhunt.main:app --host 0.0.0.0 --port 8000"]
