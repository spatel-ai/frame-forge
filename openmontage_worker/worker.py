"""Standalone worker & threshold autoscaler entrypoint for `openmontage-worker`.

Usage:
  python -m openmontage_worker.worker            # Run PostgreSQL job queue consumer
  python -m openmontage_worker.worker --scaler   # Run MIN..MAX container threshold autoscaler
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import signal
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, text

from .character_images import CHARACTER_DIR_NAME
from .claude_auth import claude_credential_note
from .config import WorkerSettings
from .progress import JobProgress
from .recipe import RECIPE_DIR, RecipeMissing, sweep_recipes
from .runner import render_youtube_job
from .scaler import DockerComposeBackend, ThresholdScaler

log = logging.getLogger("openmontage_worker")


def _build_s3_client(region: str) -> Any:
    import boto3  # type: ignore[import-untyped]
    from botocore.config import Config  # type: ignore[import-untyped]

    return boto3.client(
        "s3",
        region_name=region,
        endpoint_url=f"https://s3.{region}.amazonaws.com",
        config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
    )


class StandaloneWorker:
    """Claims queued `youtube_jobs` via `FOR UPDATE SKIP LOCKED` and renders via OpenMontage."""

    def __init__(self, settings: WorkerSettings) -> None:
        self.settings = settings
        self.worker_id = f"om-{os.uname().nodename}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self.engine = create_engine(settings.database_url, pool_pre_ping=True)
        self._stop = threading.Event()

    def request_stop(self) -> None:
        self._stop.set()

    def claim_next(self) -> dict[str, Any] | None:
        now = datetime.now(timezone.utc)
        lease_until = now + timedelta(seconds=self.settings.lease_seconds)
        with self.engine.begin() as conn:
            row = (
                conn.execute(
                    text(
                        """
                    WITH next_job AS (
                        SELECT id FROM youtube_jobs
                        WHERE status = 'queued'
                        ORDER BY created_at ASC, id ASC
                        LIMIT 1
                        FOR UPDATE SKIP LOCKED
                    )
                    UPDATE youtube_jobs y
                    SET status = 'rendering',
                        worker_id = :worker_id,
                        lease_expires_at = :lease_until,
                        attempts = y.attempts + 1,
                        updated_at = :now
                    FROM next_job
                    WHERE y.id = next_job.id
                    RETURNING y.*
                    """
                    ),
                    {"worker_id": self.worker_id, "lease_until": lease_until, "now": now},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def _load_job(self, job_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = (
                conn.execute(text("SELECT * FROM youtube_jobs WHERE id = :id"), {"id": job_id})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def _renew_lease(self, job_id: str) -> None:
        now = datetime.now(timezone.utc)
        lease_until = now + timedelta(seconds=self.settings.lease_seconds)
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    UPDATE youtube_jobs
                    SET lease_expires_at = :lease_until, updated_at = :now
                    WHERE id = :job_id AND worker_id = :worker_id
                    """
                ),
                {
                    "lease_until": lease_until,
                    "now": now,
                    "job_id": job_id,
                    "worker_id": self.worker_id,
                },
            )

    def _complete_job(
        self,
        job: dict[str, Any],
        output_path: Path,
        actual_cost_usd: float,
        plan_json: dict[str, Any] | None = None,
        *,
        recipe_saved: bool = False,
    ) -> bool:
        """Save the video and mark the job completed. True when this worker completed it."""
        now = datetime.now(timezone.utc)
        output_key: str | None = None
        output_file: str | None = output_path.name
        if self.settings.s3_bucket:
            prefix = self.settings.s3_prefix
            output_key = (
                f"{prefix}/youtube/{job['id']}/final.mp4"
                if prefix
                else f"youtube/{job['id']}/final.mp4"
            )
            _build_s3_client(self.settings.s3_region).upload_file(
                str(output_path),
                self.settings.s3_bucket,
                output_key,
                ExtraArgs={"ContentType": "video/mp4"},
            )
            output_file = None

        ref_id = f"{job['id']}#1"
        with self.engine.begin() as conn:
            res = conn.execute(
                text(
                    """
                    UPDATE youtube_jobs
                    SET status = 'completed',
                        credits_captured = true,
                        actual_cost_usd = :cost,
                        plan_json = COALESCE(CAST(:plan_json AS json), plan_json),
                        output_file = :output_file,
                        output_key = :output_key,
                        recipe_expires_at = :recipe_expires_at,
                        worker_id = NULL,
                        lease_expires_at = NULL,
                        updated_at = :now
                    WHERE id = :job_id AND worker_id = :worker_id
                    """
                ),
                {
                    "cost": actual_cost_usd,
                    "plan_json": json.dumps(plan_json) if plan_json is not None else None,
                    "output_file": output_file,
                    "output_key": output_key,
                    "recipe_expires_at": (
                        now + timedelta(days=self.settings.recipe_days) if recipe_saved else None
                    ),
                    "now": now,
                    "job_id": job["id"],
                    "worker_id": self.worker_id,
                },
            )
            # An edit holds no credits and never touches the wallet (D-106).
            if res.rowcount and not job.get("edited_from_id"):
                conn.execute(
                    text(
                        """
                        UPDATE wallets
                        SET balance_credits = balance_credits - :amt,
                            reserved_credits = reserved_credits - :amt,
                            updated_at = :now
                        WHERE user_id = :user_id
                        """
                    ),
                    {"amt": job["credits_held"], "now": now, "user_id": job["user_id"]},
                )
                conn.execute(
                    text(
                        """
                        INSERT INTO ledger_entries
                            (id, user_id, kind, credits, reserved_delta, balance_after,
                             reserved_after, ref_type, ref_id, created_at)
                        SELECT :eid, w.user_id, 'capture', -:amt, -:amt, w.balance_credits,
                               w.reserved_credits, 'youtube_job', :ref_id, :now
                        FROM wallets w WHERE w.user_id = :user_id
                        ON CONFLICT (kind, ref_type, ref_id) DO NOTHING
                        """
                    ),
                    {
                        "eid": uuid.uuid4().hex,
                        "amt": job["credits_held"],
                        "ref_id": ref_id,
                        "now": now,
                        "user_id": job["user_id"],
                    },
                )
        return bool(res.rowcount)

    def _owns(self, job_id: str) -> bool:
        """Whether this worker still holds the job (its lease was not taken over)."""
        with self.engine.connect() as conn:
            holder = conn.execute(
                text("SELECT worker_id FROM youtube_jobs WHERE id = :job_id"), {"job_id": job_id}
            ).scalar()
        return holder == self.worker_id

    def _fail_job(self, job: dict[str, Any], error: str, *, capture_charge: bool) -> None:
        now = datetime.now(timezone.utc)
        ref_id = f"{job['id']}#1"
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    UPDATE youtube_jobs
                    SET status = 'failed',
                        credits_captured = :captured,
                        needs_review = :needs_review,
                        worker_id = NULL,
                        lease_expires_at = NULL,
                        error = :error,
                        updated_at = :now
                    WHERE id = :job_id
                    """
                ),
                {
                    "captured": capture_charge,
                    "needs_review": capture_charge,
                    "error": error[:1000],
                    "now": now,
                    "job_id": job["id"],
                },
            )
            if job.get("edited_from_id"):
                return  # an edit holds no credits and never touches the wallet (D-106)
            if capture_charge:
                conn.execute(
                    text(
                        """
                        UPDATE wallets
                        SET balance_credits = balance_credits - :amt,
                            reserved_credits = reserved_credits - :amt,
                            updated_at = :now
                        WHERE user_id = :user_id
                        """
                    ),
                    {"amt": job["credits_held"], "now": now, "user_id": job["user_id"]},
                )
                kind, credits_delta = "capture", -int(job["credits_held"])
            else:
                conn.execute(
                    text(
                        """
                        UPDATE wallets
                        SET reserved_credits = reserved_credits - :amt,
                            updated_at = :now
                        WHERE user_id = :user_id
                        """
                    ),
                    {"amt": job["credits_held"], "now": now, "user_id": job["user_id"]},
                )
                kind, credits_delta = "release", 0
            conn.execute(
                text(
                    """
                    INSERT INTO ledger_entries
                        (id, user_id, kind, credits, reserved_delta, balance_after,
                         reserved_after, ref_type, ref_id, created_at)
                    SELECT :eid, w.user_id, :kind, :cdelta, -:amt, w.balance_credits,
                           w.reserved_credits, 'youtube_job', :ref_id, :now
                    FROM wallets w WHERE w.user_id = :user_id
                    ON CONFLICT (kind, ref_type, ref_id) DO NOTHING
                    """
                ),
                {
                    "eid": uuid.uuid4().hex,
                    "kind": kind,
                    "cdelta": credits_delta,
                    "amt": job["credits_held"],
                    "ref_id": ref_id,
                    "now": now,
                    "user_id": job["user_id"],
                },
            )

    def run_once(self) -> bool:
        job = self.claim_next()
        if job is None:
            return False
        work_dir = self.settings.youtube_dir / job["id"]
        if job.get("edited_from_id"):
            # An edit starts from the original video's recipe (D-106).
            job["edit_source"] = self._load_job(str(job["edited_from_id"]))
        done = threading.Event()

        def heartbeat() -> None:
            interval = max(10.0, self.settings.lease_seconds / 3.0)
            while not done.wait(interval):
                try:
                    self._renew_lease(job["id"])
                except Exception:
                    log.exception("Failed to renew lease for %s", job["id"])

        hb = threading.Thread(target=heartbeat, daemon=True)
        hb.start()
        started = time.monotonic()
        progress = JobProgress(self.engine, job["id"], self.worker_id)
        # A job taken over after a crash or a restart starts again from the beginning.
        progress(
            "Restarted after an interruption"
            if int(job.get("attempts") or 1) > 1
            else "Getting started"
        )
        try:
            outcome = render_youtube_job(job, work_dir, self.settings, progress)
            log.info("youtube %s | [4/5] saving the video", job["id"])
            progress("Saving the video")
            progress.close()
            completed = self._complete_job(
                job,
                outcome.output_path,
                outcome.actual_cost_usd,
                plan_json=outcome.plan_json,
                recipe_saved=outcome.recipe_saved,
            )
            if completed:
                # The video stays unless it is in S3, and a Character Studio job's pictures stay
                # with it; a recipe stays for later edits (D-106).
                keep = (
                    set()
                    if self.settings.s3_bucket
                    else {outcome.output_path.name, CHARACTER_DIR_NAME}
                )
                if outcome.recipe_saved:
                    keep.add(RECIPE_DIR)
                _clean_work_dir(work_dir, keep=keep)
            log.info(
                "youtube %s | [5/5] completed in %.0fs, cost $%.4f",
                job["id"],
                time.monotonic() - started,
                outcome.actual_cost_usd,
            )
        except Exception as exc:
            progress.close()
            log.exception(
                "youtube %s | FAILED after %.0fs: %s", job["id"], time.monotonic() - started, exc
            )
            # Only the worker that still holds the job may delete its folder: after a lost lease
            # another worker may be making the same video in it.
            owned = self._owns(job["id"])
            # The reason is in the FAILED log line; never store raw render output for customers.
            self._fail_job(
                job,
                str(exc)
                if isinstance(exc, RecipeMissing)
                else ("We could not render this video. Please try again."),
                # An edit is free and makes no paid call (D-104, D-106).
                capture_charge=(job.get("tier") == "premium" and not job.get("edited_from_id")),
            )
            if owned:
                _clean_work_dir(work_dir, keep=set())
        finally:
            done.set()
            hb.join(timeout=2)
        return True

    def sweep(self) -> int:
        """Delete expired recipes and keep all of them under the size limit (D-106)."""
        return sweep_recipes(
            self.engine,
            self.settings.youtube_dir,
            max_bytes=int(self.settings.recipe_max_gb * 1024**3),
            now=datetime.now(timezone.utc),
        )

    def run_forever(self) -> None:
        next_sweep = 0.0
        while not self._stop.is_set():
            if time.monotonic() >= next_sweep:
                self.sweep()
                next_sweep = time.monotonic() + 3600
            try:
                worked = self.run_once()
            except Exception:
                log.exception("Worker loop error")
                worked = False
            if not worked:
                self._stop.wait(self.settings.poll_interval_seconds)


def _clean_work_dir(work_dir: Path, *, keep: set[str]) -> None:
    """Delete a finished job's working files. `keep` names what stays: the video the backend
    serves from disk, a Character Studio job's pictures, and the recipe for later edits (D-106).
    An empty set deletes the whole folder (the job failed and the log line has the reason, or the
    video is in S3 and there is no recipe). Never fails the job: a leftover file is only disk."""
    try:
        if not keep:
            shutil.rmtree(work_dir, ignore_errors=True)
            return
        if not work_dir.is_dir():
            return
        for child in work_dir.iterdir():
            if child.name in keep:
                continue
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
    except OSError:
        log.warning("Could not clean the working folder %s", work_dir)


def run_scaler(settings: WorkerSettings, *, stop_event: threading.Event) -> None:
    engine = create_engine(settings.database_url, pool_pre_ping=True)
    backend = DockerComposeBackend(
        compose_file=os.getenv("YT_COMPOSE_FILE", "docker-compose.server.yml"),
        env_file=os.getenv("YT_COMPOSE_ENV_FILE") or None,
        project_dir=os.getenv("YT_COMPOSE_PROJECT_DIR", "."),
    )
    scaler = ThresholdScaler(
        backend,
        min_workers=settings.min_workers,
        max_workers=settings.max_workers,
        max_concurrent_per_worker=settings.max_concurrent_per_worker,
        scale_down_idle_seconds=settings.scale_down_idle_seconds,
    )
    while not stop_event.is_set():
        try:
            with engine.connect() as conn:
                queued = conn.execute(
                    text("SELECT count(*) FROM youtube_jobs WHERE status = 'queued'")
                ).scalar_one()
                active = conn.execute(
                    text(
                        "SELECT count(*) FROM youtube_jobs "
                        "WHERE status IN ('planning','assets_ready','rendering','uploading')"
                    )
                ).scalar_one()
            scaler.reconcile(queued_jobs=int(queued), active_jobs=int(active))
        except Exception:
            log.exception("Scaler reconciliation tick failed")
        stop_event.wait(5.0)


def main(argv: list[str] | None = None) -> int:
    level = os.getenv("AVATAR_LOG_LEVEL", "INFO").strip().upper() or "INFO"
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        stream=sys.stderr,
    )
    logging.captureWarnings(True)
    parser = argparse.ArgumentParser(description="OpenMontage worker & threshold scaler")
    parser.add_argument("--scaler", action="store_true", help="Run threshold container scaler")
    args = parser.parse_args(argv)
    settings = WorkerSettings()
    stop_event = threading.Event()

    if args.scaler:
        signal.signal(signal.SIGTERM, lambda *_: stop_event.set())
        signal.signal(signal.SIGINT, lambda *_: stop_event.set())
        run_scaler(settings, stop_event=stop_event)
        return 0

    worker = StandaloneWorker(settings)
    log.info("%s", claude_credential_note(os.environ))
    signal.signal(signal.SIGTERM, lambda *_: worker.request_stop())
    signal.signal(signal.SIGINT, lambda *_: worker.request_stop())
    worker.run_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
