# Built from the repo root so it can use the workspace lock:
#   docker build -f platform/git-proxy/Dockerfile .
FROM python:3.12-slim-bookworm

RUN apt-get update \
 && apt-get install -y --no-install-recommends git \
 && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.13.17 /uv /usr/local/bin/uv

WORKDIR /app
COPY . .
RUN uv sync --frozen --no-dev --package sfai-git-proxy --no-install-workspace \
 && uv sync --frozen --no-dev --package sfai-git-proxy --no-editable

RUN useradd --system --uid 10001 --home-dir /data gitproxy && mkdir /data && chown gitproxy /data
USER gitproxy
ENV PATH=/app/.venv/bin:$PATH \
    SFAI_GIT_PROXY_RULES_FILE=/app/platform/git-proxy/rules.yaml \
    GIT_CONFIG_NOSYSTEM=1
EXPOSE 8080
CMD ["sfai-git-proxy"]
