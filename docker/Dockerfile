# Nova en conteneur (machine maison Linux) : backend et interface dans un même conteneur, Ollama à côté
# (voir docker-compose.yml). Construction : docker compose build
FROM node:24-bookworm-slim AS ui
WORKDIR /app/livekit_app
COPY livekit_app/package.json livekit_app/pnpm-lock.yaml ./
RUN npx --yes pnpm@9.15.9 install --frozen-lockfile
COPY livekit_app/ ./
RUN rm -rf .next node_modules/.cache \
 && printf 'LIVEKIT_URL=ws://127.0.0.1:7880\nLIVEKIT_API_KEY=devkey\nLIVEKIT_API_SECRET=secret\nAGENT_NAME=\n' > .env.local \
 && npx --yes pnpm@9.15.9 build

FROM python:3.12-slim-bookworm
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
COPY --from=ui /usr/local/bin/node /usr/local/bin/node
# npm et npx (serveurs MCP lancés par npx), Claude Code pour l'IA cloud, gh pour les tickets GitHub. Installés
# avant ENV HOME=/data : ils restent dans l'image, la connexion (/login, gh auth login) va dans le volume /data.
COPY --from=ui /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl gh git procps tini tzdata \
 && rm -rf /var/lib/apt/lists/*
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
 && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
 && npm install -g @anthropic-ai/claude-code \
 && npm cache clean --force
WORKDIR /app
ENV UV_PROJECT_ENVIRONMENT=/app/.venv UV_LINK_MODE=copy
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev
COPY backend/ backend/
COPY mcp_servers/ mcp_servers/
COPY config.yaml config.example.yaml mcp.yaml ./
COPY docker/ docker/
COPY --from=ui /app/livekit_app /app/livekit_app
# /data : configuration (config.local.yaml, écrit par l'assistant), mémoire, jetons, base de conversations.
ENV HOME=/data \
    PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    NOVA_CONFIG_LOCAL=/data/config.local.yaml \
    NOVA_CONFIG_DEFAULTS=/app/docker/config.docker.yaml \
    NOVA_UI_HOST=0.0.0.0 \
    DISABLE_AUTOUPDATER=1
VOLUME /data
EXPOSE 8430
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s CMD curl -fsS http://127.0.0.1:8420/api/health || exit 1
ENTRYPOINT ["/usr/bin/tini", "--", "/app/docker/entrypoint.sh"]
