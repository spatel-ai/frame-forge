FROM python:3.12-slim

# Node 22 + FFmpeg + Chromium runtime for HyperFrames / OpenMontage video_compose.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        curl ca-certificates gnupg ffmpeg chromium \
    && curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*

# Claude Code CLI for the scene planner and Atelier HTML (`claude -p`, D-088).
ARG INSTALL_CLAUDE_CLI=true
RUN if [ "$INSTALL_CLAUDE_CLI" = "true" ]; then \
        curl -fsSL https://claude.ai/install.sh | bash \
        && cp -L /root/.local/bin/claude /usr/local/bin/claude \
        && chmod 755 /usr/local/bin/claude \
        && rm -rf /root/.local/share/claude /root/.local/bin/claude; \
    fi

ENV PYTHONUNBUFFERED=1 \
    CLAUDE_CONFIG_DIR=/data/claude-cli \
    DISABLE_AUTOUPDATER=1 \
    AVATAR_DATA_DIR=/data \
    OPENMONTAGE_CACHE_MAX_GB=20 \
    CHROME_PATH=/usr/bin/chromium

WORKDIR /worker
COPY openmontage_worker /worker/openmontage_worker
RUN pip install --no-cache-dir sqlalchemy psycopg[binary] boto3 pydantic httpx

RUN useradd --system --uid 10001 --home-dir /worker worker \
    && mkdir -p /data/youtube /data/om-cache \
    && chown -R worker:worker /data /worker
USER worker
VOLUME ["/data"]

CMD ["python", "-m", "openmontage_worker.worker"]
