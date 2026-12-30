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

# Mithi v2 Flash: the free YouTube narration voice, run on this CPU (D-094). Versions are the
# ones the 2026-12-18 samples were made with. torch comes from the CPU-only index (the default
# index pulls several GB of CUDA) and stays at 2.9: 2.16 removed torch.jit.script, which
# misaki's curated-transformers still calls. The model is pinned to a Hugging Face commit and
# baked in, so nothing is downloaded at run time. ~1.5 GB in all.
ARG MITHI_REVISION=1fc0dd68496a2483508ec764d310146c41ff90be
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu "torch==2.9.1" \
    && pip install --no-cache-dir \
        "transformers==5.27.1" "safetensors==0.8.0" "sentencepiece==0.2.3" "soundfile==0.14.0" \
        "misaki[en]==0.9.4" "espeakng-loader==0.2.4" "phonemizer-fork==3.3.2" "spacy==3.8.21" \
        "num2words==0.5.14" "huggingface_hub" \
        "en_core_web_sm @ https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl" \
    && hf download Oomni/mithi-v2-flash --revision "$MITHI_REVISION" --local-dir /opt/mithi \
        --exclude "assets/*" \
    && rm -rf /opt/mithi/.cache /root/.cache/huggingface \
    && chmod -R a+rX /opt/mithi
ENV YT_MITHI_MODEL_DIR=/opt/mithi \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1

# Two users (D-093):
# - worker (uid 10001, as the backend) claims jobs and owns /data, which holds every customer's
#   files. /data is 700 and the worker re-checks that before each agent run.
# - agent (uid 10002) runs Claude Code with tools inside /openmontage. It cannot read /data and
#   gets no database, payment, storage or provider secrets (claude_cli.agent_env).
# sudo lets the worker do exactly four things as agent: start claude, remove an agent project
# folder (two paths) after a job, and clear Remotion's build cache before a job (D-097).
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
        'worker ALL=(agent) NOPASSWD: /usr/bin/rm -rf -- /openmontage/remotion-composer/node_modules/.cache' \
        > /etc/sudoers.d/ff-agent \
    && chmod 440 /etc/sudoers.d/ff-agent \
    && visudo -cf /etc/sudoers.d/ff-agent

# HyperFrames, one exact version for every render (D-110). OpenMontage and the agent run plain
# `npx hyperframes`, which downloads the newest release unless a global copy exists. Installed as
# root, so no render can replace it.
ARG HYPERFRAMES_VERSION=0.10.46
RUN npm install -g --no-audit --no-fund "hyperframes@$HYPERFRAMES_VERSION"

# Remotion, the renderer the local OpenMontage runs used, and its headless browser. Installed as
# agent, the user that renders. three.js for Cinematic (D-100),
# pinned, added next to OpenMontage's own packages without changing its package files.
USER agent
RUN cd /openmontage/remotion-composer \
    && npm ci --no-audit --no-fund \
    && npm install --no-save --no-audit --no-fund \
        three@0.180.0 @react-three/fiber@8.18.0 @remotion/three@4.0.484 \
    && npx remotion browser ensure
# Fail the build unless plain npx runs that version, for the agent (Studio, Cinematic) and for the
# worker (Standard).
RUN test "$(npx --offline hyperframes --version)" = "$HYPERFRAMES_VERSION"

USER worker
RUN test "$(npx --offline hyperframes --version)" = "$HYPERFRAMES_VERSION"
# The worker code last, so a code change rebuilds only this layer.
COPY --chown=worker:worker openmontage_worker /worker/openmontage_worker
# Prove the Mithi voice loads and speaks as the worker user (fails the build if it cannot).
RUN python -c "from pathlib import Path; from openmontage_worker.mithi_voice import synthesize_narration as s; s(narration='Hello from Frameforge.', language='English', out_path=Path('/tmp/mithi-check.wav'), model_dir=Path('/opt/mithi'), threads=2)" \
    && rm -f /tmp/mithi-check.wav
VOLUME ["/data"]

CMD ["python", "-m", "openmontage_worker.worker"]
