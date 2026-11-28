# Pathogen Data Network agent: MCP servers, AG-UI agent and chat UI. Built from the repo root:
# docker build -f pdn-agent/Dockerfile -t pdn-agent .

# JS bundle of the chat UI and widgets of the MCP servers
FROM node:24-slim AS js
WORKDIR /repo
# CA certificates for the vp binary
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates && rm -rf /var/lib/apt/lists/* \
  && npm install -g pnpm@12.10.1
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml tsconfig.json vite.config.ts ./
COPY packages/js/package.json packages/js/
COPY packages/solid/package.json packages/solid/
COPY pdn-agent/package.json pdn-agent/
# No scripts: `prepare` installs git hooks
RUN pnpm install --frozen-lockfile --ignore-scripts
COPY packages/js packages/js
COPY packages/solid packages/solid
COPY pdn-agent/build-widgets.js pdn-agent/
COPY pdn-agent/mcp_servers/widgets pdn-agent/mcp_servers/widgets
RUN pnpm exec vp run --filter @vemonet/light-chat --filter pdn-agent build

# Python workspace, with the JS bundle in the light-chat package and the bundled widgets
FROM ghcr.io/astral-sh/uv:0.11.21-python3.13-trixie-slim
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_NO_DEV=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY packages/python packages/python
COPY pdn-agent pdn-agent
COPY --from=js /repo/packages/js/dist/index.js packages/python/src/light_chat_ui/static/light-chat.js
COPY --from=js /repo/pdn-agent/mcp_servers/widgets/dist pdn-agent/mcp_servers/widgets/dist
# Editable: the modules of the agent stay in /app/pdn-agent with the files they read, for its `pdn-agent` command
RUN uv sync --frozen --package pdn-agent

# Non-root user, owning the folder of the logs and of the index
RUN useradd --create-home --uid 1000 app && mkdir -p /app/pdn-agent/data && chown app /app/pdn-agent/data
USER app
WORKDIR /app/pdn-agent
ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000
# Number of uvicorn worker processes. One: the NCBI, GEO and PubMed tools pace their requests to the NCBI limit
# per IP (3/s, 10/s with NCBI_API_KEY) within a process, each worker would add its own share.
# Override it in .env, e.g. WEB_CONCURRENCY=4 with NCBI_API_KEY set
ENV WEB_CONCURRENCY=1
# `X-Forwarded-*` headers trusted from any reverse proxy
ENV FORWARDED_ALLOW_IPS=*
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/info')"
# Indexes the tools once, then starts the workers
CMD ["pdn-agent", "serve", "--host", "0.0.0.0"]
