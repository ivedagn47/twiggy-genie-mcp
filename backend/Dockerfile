# FastAPI backend: commerce API, MCP server at /mcp and the Genie agent.
# Build context is the repo root (docker-compose.yml, render.yaml), so the image carries the
# dataset at /data for the seed step: config's dataset_dir is <repo>/data, and /app's parent is /.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_NO_SYNC=1 PATH="/app/.venv/bin:$PATH"
WORKDIR /app

# Dependencies first, so code changes don't reinstall them.
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY backend/ ./
COPY data/ /data/
RUN uv sync --frozen --no-dev

EXPOSE 8000
# Migrate, load the dataset (idempotent upsert), then serve. Every deploy migrates before it
# takes traffic. Listens on $PORT (Render sets it; keep it 8000, since Genie reaches its own
# /mcp at GENIE_MCP_URL, http://127.0.0.1:8000/mcp by default).
CMD ["sh", "-c", "alembic upgrade head && python -m app.db.seed && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
