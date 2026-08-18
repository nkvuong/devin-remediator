FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml ./
RUN pip install --upgrade pip && pip install .

COPY src ./src
COPY templates ./templates
COPY scripts ./scripts
COPY sim ./sim

ENV PYTHONPATH=/app/src

EXPOSE 8000

CMD ["uvicorn", "remediator.app:app", "--host", "0.0.0.0", "--port", "8000"]
