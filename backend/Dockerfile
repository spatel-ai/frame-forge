FROM python:3.13-slim

# ffmpeg: the mock provider, banner joining and templates need it (D-019).
# curl: used only by the healthcheck.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg curl \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.12.24 /uv /uvx /bin/

# Claude Code CLI: script generation and YouTube planning run `claude -p` (D-089). Official
# native installer (https://code.claude.com/docs/en/setup.md); the binary is copied out of
# root's home so the unprivileged `app` user can run it. Build with
# --build-arg INSTALL_CLAUDE_CLI=false to leave it out (Claude then falls back to the mock).
ARG INSTALL_CLAUDE_CLI=true
RUN if [ "$INSTALL_CLAUDE_CLI" = "true" ]; then \
        curl -fsSL https://claude.ai/install.sh | bash \
        && cp -L /root/.local/bin/claude /usr/local/bin/claude \
        && chmod 755 /usr/local/bin/claude \
        && rm -rf /root/.local/share/claude /root/.local/bin/claude; \
    fi

ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 PYTHONUNBUFFERED=1 \
    AVATAR_DATA_DIR=/data UV_NO_CACHE=1 \
    CLAUDE_CONFIG_DIR=/data/claude-cli DISABLE_AUTOUPDATER=1

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY . .
RUN uv sync --frozen --no-dev && chmod +x docker-entrypoint.sh

RUN useradd --system --uid 10001 --home-dir /app app \
    && mkdir /data && chown app:app /data
USER app
VOLUME /data
EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=40s --retries=5 \
    CMD curl -fsS "http://127.0.0.1:${PORT:-8000}/healthz" || exit 1

ENTRYPOINT ["./docker-entrypoint.sh"]
