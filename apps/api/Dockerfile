# syntax=docker/dockerfile:1
FROM ghcr.io/astral-sh/uv:0.13.16 AS uv

FROM python:3.12.8-slim-bookworm AS runtime
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

RUN groupadd --gid 10001 app && useradd --uid 10001 --gid app --create-home app
WORKDIR /app
COPY --from=uv /uv /uvx /usr/local/bin/
COPY apps/api/pyproject.toml apps/api/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY apps/api/src ./src
COPY evals ./evals
COPY apps/api/migrations ./migrations
COPY apps/api/alembic.ini ./
RUN uv sync --frozen --no-dev && mkdir -p /var/log/reviewlens && chown -R app:app /app /var/log/reviewlens
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3).status==200 else 1)"]
CMD ["/app/.venv/bin/uvicorn", "reviewlens.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
