# Built from the repo root so it can use the workspace lock:
#   docker build -f mcp-servers/Dockerfile .
FROM python:3.12-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.13.17 /uv /usr/local/bin/uv

WORKDIR /app
COPY . .
RUN uv sync --frozen --no-dev --package sfai-mcp --no-install-workspace \
 && uv sync --frozen --no-dev --package sfai-mcp --no-editable

RUN useradd --system --uid 10002 --no-create-home mcp
USER mcp
ENV PATH=/app/.venv/bin:$PATH \
    SFAI_MCP_HOST=0.0.0.0 \
    SFAI_MCP_PORT=8080
EXPOSE 8080
CMD ["sfai-mcp"]
