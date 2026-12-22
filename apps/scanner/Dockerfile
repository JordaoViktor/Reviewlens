# syntax=docker/dockerfile:1
# Restricted scanner image: trusted binaries only, unprivileged user, no host mounts.
# Pin digests for production builds; the compose file also drops capabilities and enforces
# no-new-privileges, read-only root filesystem and an internal-only network.
FROM node:24.11.1-bookworm-slim AS js-deps
WORKDIR /js
RUN npm install --global pnpm@12.29.0
COPY apps/scanner/js/package.json apps/scanner/js/pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY apps/scanner/js/eslint.config.mjs ./

FROM ghcr.io/astral-sh/uv:0.13.16 AS uv

FROM python:3.12.8-slim-bookworm AS scanner
ARG GITLEAKS_VERSION=8.30.1
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 UV_LINK_MODE=copy
RUN groupadd --gid 10001 scanner && useradd --uid 10001 --gid scanner --create-home scanner
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates tar \
    && rm -rf /var/lib/apt/lists/*
# Trusted pinned analysis tools.
RUN pip install --no-cache-dir "ruff==0.17.7" "bandit==1.9.4"
RUN ARCH="$(dpkg --print-architecture)"; \
    case "$ARCH" in amd64) GARCH=x64 ;; arm64) GARCH=arm64 ;; *) echo "unsupported arch $ARCH"; exit 1 ;; esac; \
    curl -fsSL "https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}/gitleaks_${GITLEAKS_VERSION}_linux_${GARCH}.tar.gz" \
    | tar -xz -C /usr/local/bin gitleaks
# Optional Semgrep CE: build with --build-arg INSTALL_SEMGREP=true and a reviewed SEMGREP_VERSION.
ARG INSTALL_SEMGREP=false
ARG SEMGREP_VERSION=1.95.0
RUN if [ "$INSTALL_SEMGREP" = "true" ]; then pip install --no-cache-dir "semgrep==${SEMGREP_VERSION}"; fi

WORKDIR /app
COPY --from=uv /uv /uvx /usr/local/bin/
COPY apps/api/pyproject.toml apps/api/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY apps/api/src ./src
RUN uv sync --frozen --no-dev
COPY apps/scanner/configs /app/scanner-assets/configs
COPY apps/scanner/rules /app/scanner-assets/rules
COPY --from=js-deps /js /app/scanner-assets/js
ENV SCANNER_ASSETS_DIR=/app/scanner-assets
RUN chown -R scanner:scanner /app && mkdir -p /var/log/reviewlens && chown -R scanner:scanner /var/log/reviewlens
USER scanner
EXPOSE 9000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:9000/healthz', timeout=3).status==200 else 1)"]
CMD ["/app/.venv/bin/uvicorn", "reviewlens.scanners.service:app", "--host", "0.0.0.0", "--port", "9000"]
