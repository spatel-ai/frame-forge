#!/bin/sh
set -e
# Media files live here. On a host that mounts a disk (Render), stop early with a plain message
# if the app user cannot write to it, instead of failing on the first upload.
DATA_DIR="${AVATAR_DATA_DIR:-/data}"
if ! touch "$DATA_DIR/.write-check" 2>/dev/null; then
    echo "Cannot write to $DATA_DIR as $(id -un). Mount a writable disk there." >&2
    exit 1
fi
rm -f "$DATA_DIR/.write-check"
uv run --no-sync alembic upgrade head
# Exactly ONE worker: the job poller and the payment reconciler run inside this process.
# Several workers would poll fal.ai and Razorpay several times over. Do not raise it.
# PORT: Render sets it (10000 by default); docker compose leaves it unset, so 8000.
exec uv run --no-sync uvicorn app.main:create_app --factory --host 0.0.0.0 --port "${PORT:-8000}" --workers 1
