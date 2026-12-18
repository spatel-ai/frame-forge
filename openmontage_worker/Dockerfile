FROM python:3.12-slim

# Node 22 + FFmpeg + Chromium runtime for HyperFrames / OpenMontage video_compose.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        curl ca-certificates gnupg git ffmpeg chromium \
    && curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*

# Claude Code CLI for the scene planner and Atelier HTML (`claude -p`, D-089).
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
    OPENMONTAGE_REPO_DIR=/openmontage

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

COPY openmontage_worker /worker/openmontage_worker

RUN useradd --system --uid 10001 --home-dir /worker worker \
    && mkdir -p /data/youtube /data/om-cache \
    && chown -R worker:worker /data /worker /openmontage
USER worker
# Fetch the HyperFrames CLI into the worker's npx cache now, so the first video does not wait on
# a download. 0.10.46 is the version the local test render used.
RUN npx --yes hyperframes@0.10.46 --version
# Prove the Mithi voice loads and speaks as the worker user (fails the build if it cannot).
RUN python -c "from pathlib import Path; from openmontage_worker.mithi_voice import synthesize_narration as s; s(narration='Hello from Frameforge.', language='English', out_path=Path('/tmp/mithi-check.wav'), model_dir=Path('/opt/mithi'), threads=2)" \
    && rm -f /tmp/mithi-check.wav
VOLUME ["/data"]

CMD ["python", "-m", "openmontage_worker.worker"]
