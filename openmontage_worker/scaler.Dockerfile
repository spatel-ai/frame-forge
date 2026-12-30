# The worker scaler (`worker-scaler` in docker-compose.server.yml): the worker's Python code and the
# Docker CLI with Compose, without the render tools. Separate from the worker image on purpose: the
# image that runs the Claude agent must not hold a Docker client (D-109).
FROM docker:28.5.2-cli AS docker-cli

FROM python:3.12-slim
COPY --from=docker-cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker-cli /usr/local/libexec/docker/cli-plugins/docker-compose /usr/local/libexec/docker/cli-plugins/docker-compose
RUN pip install --no-cache-dir sqlalchemy psycopg[binary] httpx \
    && docker compose version
WORKDIR /worker
COPY openmontage_worker /worker/openmontage_worker
ENV PYTHONUNBUFFERED=1
# Runs as root: only root can open the mounted Docker socket and read server.env.
CMD ["python", "-m", "openmontage_worker.worker", "--scaler"]
