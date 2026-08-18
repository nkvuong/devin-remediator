FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# Install deps first (cached layer).
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

# Copy source and run from the venv (uv installs the package as editable via the workspace).
COPY src ./src
COPY templates ./templates
COPY scripts ./scripts
COPY sim ./sim
COPY issues.json ./

ENV WEB_PORT=8000

EXPOSE ${WEB_PORT}

CMD ["sh", "-c", "uv run uvicorn remediator.app:app --host 0.0.0.0 --port ${WEB_PORT}"]
