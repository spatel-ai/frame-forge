FROM python:3.12-slim

# Node 22 + FFmpeg + Chromium runtime for Remotion / HyperFrames / OpenMontage video_compose;
# sudo lets the worker start the Claude agent as the separate `agent` user (D-093).
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        curl ca-certificates gnupg git ffmpeg chromium sudo \
    && curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*

# Claude Code CLI: narration and the OpenMontage agent (`claude -p`, D-089, D-093).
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
    CHROME_PATH=/usr/bin/chromium \
    OPENMONTAGE_REPO_DIR=/openmontage \
    YT_AGENT_USER=agent

# OpenMontage lives inside the image, pinned to the commit tested with this worker, so a server
# needs no separate clone. Change OPENMONTAGE_REF to move to another OpenMontage version.
ARG OPENMONTAGE_REF=816c0f8aa4ab23ca1b0363282592a6441a1efd28
RUN git clone https://github.com/OpenMontageInc/OpenMontage.git /openmontage \
    && git -C /openmontage checkout --quiet "$OPENMONTAGE_REF" \
    && rm -rf /openmontage/.git

WORKDIR /worker
RUN pip install --no-cache-dir sqlalchemy psycopg[binary] boto3 pydantic httpx
# OpenMontage's own Python libraries (pyyaml, jsonschema, ...).
RUN pip install --no-cache-dir -r /openmontage/requirements.txt

# Two users (D-093):
# - worker (uid 10001, as the backend) claims jobs and owns /data, which holds every customer's
#   files. /data is 700 and the worker re-checks that before each agent run.
# - agent (uid 10002) runs Claude Code with tools inside /openmontage. It cannot read /data and
#   gets no database, payment, storage or provider secrets (claude_cli.agent_env).
# sudo lets the worker do exactly three things as agent: start claude, and remove an agent
# project folder after a job.
RUN useradd --system --uid 10001 --home-dir /worker worker \
    && useradd --system --uid 10002 --create-home --home-dir /home/agent --shell /bin/bash agent \
    && usermod -aG agent worker \
    && mkdir -p /data/youtube /data/om-cache \
    && chown -R worker:worker /data /worker \
    && chmod 700 /data \
    && chown -R agent:agent /openmontage \
    && chmod -R g+rwX /openmontage \
    && printf '%s\n' \
        'Defaults:worker !requiretty' \
        'worker ALL=(agent) NOPASSWD:SETENV: /usr/local/bin/claude' \
        'worker ALL=(agent) NOPASSWD: /usr/bin/rm -rf -- /openmontage/projects/ff-*' \
        'worker ALL=(agent) NOPASSWD: /usr/bin/rm -rf -- /openmontage/remotion-composer/projects/ff-*' \
        > /etc/sudoers.d/ff-agent \
    && chmod 440 /etc/sudoers.d/ff-agent \
    && visudo -cf /etc/sudoers.d/ff-agent

# Remotion, the renderer the local OpenMontage runs used, and its headless browser; plus the
# HyperFrames CLI. Installed as agent, the user that renders.
USER agent
RUN cd /openmontage/remotion-composer \
    && npm ci --no-audit --no-fund \
    && npx remotion browser ensure
RUN npx --yes hyperframes@0.10.46 --version

# The worker's own HyperFrames cache, for YT_AUTHOR_MODE=atelier.
USER worker
RUN npx --yes hyperframes@0.10.46 --version
# The worker code last, so a code change rebuilds only this layer.
COPY --chown=worker:worker openmontage_worker /worker/openmontage_worker
VOLUME ["/data"]

CMD ["python", "-m", "openmontage_worker.worker"]
