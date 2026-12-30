"""Standalone worker & threshold autoscaler entrypoint for `openmontage-worker`.

Usage:
  python -m openmontage_worker.worker            # Run PostgreSQL job queue consumer
  python -m openmontage_worker.worker --long-only # Only the tasks of long videos (local use)
  python -m openmontage_worker.worker --scaler   # Run MIN..MAX container threshold autoscaler
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import platform
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, Engine, create_engine, text

from .claude_auth import claude_credential_note
from .config import WorkerSettings
from .long_tasks import LongVideoTasks
from .progress import JobProgress
from .recipe import RECIPE_DIR, RecipeMissing, sweep_recipes
from .runner import render_youtube_job
from .scaler import DockerComposeBackend, ThresholdScaler, worker_host

log = logging.getLogger("openmontage_worker")

# A claim is the worker id AND the attempt number: `attempts` goes up with every claim, so a worker
# whose lease was taken over (even by itself) can no longer change the job. Every write a claim
# makes to its job uses this condition.
_HELD_BY_CLAIM = """
    id = :job_id AND worker_id = :worker_id AND attempts = :attempt
    AND status IN ('planning', 'assets_ready', 'rendering', 'uploading')
"""


class SettlementConflict(RuntimeError):
    """The job's hold cannot be settled this way: it was already settled the other way, or there
    is no hold. `settled` is the settlement that exists, if any."""

    def __init__(self, message: str, settled: str | None) -> None:
        super().__init__(message)
        self.settled = settled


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

    def __init__(self, settings: WorkerSettings, *, long_only: bool = False) -> None:
        self.settings = settings
        # Next to a backend that makes single videos itself (YT_IN_PROCESS_WORKER), this worker
        # must leave those alone.
        self.long_only = long_only
        self.worker_id = f"om-{platform.node()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self.engine = create_engine(settings.database_url, pool_pre_ping=True)
        self._stop = threading.Event()
        self.long = LongVideoTasks(
            self.engine,
            settings,
            self.worker_id,
            settle=self._settle_or_flag,
            store=self._store_video,
            discard=self._delete_upload,
        )
        self._long_first = False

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
                        WHERE status = 'queued' AND kind = 'single'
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

    def _claim_params(self, job: dict[str, Any]) -> dict[str, Any]:
        """The values `_HELD_BY_CLAIM` needs."""
        return {"job_id": job["id"], "worker_id": self.worker_id, "attempt": job["attempts"]}

    def _renew_lease(self, job: dict[str, Any]) -> bool:
        """Extend the lease. False when this claim no longer holds the job."""
        now = datetime.now(timezone.utc)
        lease_until = now + timedelta(seconds=self.settings.lease_seconds)
        with self.engine.begin() as conn:
            res = conn.execute(
                text(
                    f"""
                    UPDATE youtube_jobs
                    SET lease_expires_at = :lease_until, updated_at = :now
                    WHERE {_HELD_BY_CLAIM}
                    """
                ),
                {"lease_until": lease_until, "now": now, **self._claim_params(job)},
            )
        return bool(res.rowcount)

    def _settle(self, conn: Connection, job: dict[str, Any], kind: str) -> None:
        """Capture or release the job's hold once, in the caller's transaction. The same rules as
        `app/wallet/ledger.py` (this package cannot import it): the wallet row is locked first, a
        repeat changes nothing, the amount is the one on the hold, and a hold settled the other
        way raises SettlementConflict before anything is written."""
        user_id, ref_id = job["user_id"], f"{job['id']}#1"
        conn.execute(
            text("SELECT 1 FROM wallets WHERE user_id = :user_id FOR UPDATE"), {"user_id": user_id}
        )
        entries: dict[str, int] = {
            row.kind: int(row.reserved_delta)
            for row in conn.execute(
                text(
                    "SELECT kind, reserved_delta FROM ledger_entries WHERE user_id = :user_id "
                    "AND ref_type = 'youtube_job' AND ref_id = :ref_id"
                ),
                {"user_id": user_id, "ref_id": ref_id},
            )
        }
        if kind in entries:
            return
        other = "release" if kind == "capture" else "capture"
        if other in entries:
            raise SettlementConflict(f"the hold for {ref_id} was already {other}d", other)
        if "hold" not in entries:
            raise SettlementConflict(f"no hold to {kind} for {ref_id}", None)
        amount = entries["hold"]
        params = {
            "credits": -amount if kind == "capture" else 0,
            "reserved": -amount,
            "now": datetime.now(timezone.utc),
            "user_id": user_id,
        }
        conn.execute(
            text(
                """
                UPDATE wallets
                SET balance_credits = balance_credits + :credits,
                    reserved_credits = reserved_credits + :reserved,
                    updated_at = :now
                WHERE user_id = :user_id
                """
            ),
            params,
        )
        conn.execute(
            text(
                """
                INSERT INTO ledger_entries
                    (id, user_id, kind, credits, reserved_delta, balance_after,
                     reserved_after, ref_type, ref_id, created_at)
                SELECT :eid, w.user_id, :kind, :credits, :reserved, w.balance_credits,
                       w.reserved_credits, 'youtube_job', :ref_id, :now
                FROM wallets w WHERE w.user_id = :user_id
                """
            ),
            {**params, "eid": uuid.uuid4().hex, "kind": kind, "ref_id": ref_id},
        )

    def _settle_or_flag(self, conn: Connection, job: dict[str, Any], kind: str) -> None:
        """Settle the hold of a job this transaction ends. A ledger that contradicts it moves
        nothing and flags the job for staff."""
        try:
            self._settle(conn, job, kind)
        except SettlementConflict as exc:
            log.error("youtube %s | needs review: %s", job["id"], exc)
            conn.execute(
                text(
                    "UPDATE youtube_jobs SET needs_review = true, credits_captured = :captured "
                    "WHERE id = :job_id"
                ),
                {"captured": exc.settled == "capture", "job_id": job["id"]},
            )

    def _store_video(
        self, job: dict[str, Any], output_path: Path, attempt_dir: str
    ) -> tuple[str | None, str | None]:
        """Upload the video when there is a bucket: (file name on this disk, S3 key), one of
        them set. Each attempt has its own key, so a late upload never replaces the winner's."""
        if not self.settings.s3_bucket:
            return output_path.name, None
        prefix = self.settings.s3_prefix
        name = f"youtube/{job['id']}/{attempt_dir}/final.mp4"
        output_key = f"{prefix}/{name}" if prefix else name
        _build_s3_client(self.settings.s3_region).upload_file(
            str(output_path),
            self.settings.s3_bucket,
            output_key,
            ExtraArgs={"ContentType": "video/mp4"},
        )
        return None, output_key

    def _complete_job(
        self,
        job: dict[str, Any],
        output_path: Path,
        actual_cost_usd: float,
        plan_json: dict[str, Any] | None = None,
        *,
        recipe_saved: bool = False,
    ) -> bool:
        """Save the video and mark the job completed. False when this claim no longer holds the
        job: then the job, its files and the wallet are left as they are."""
        if not self._owns(job):
            return False
        now = datetime.now(timezone.utc)
        output_file, output_key = self._store_video(job, output_path, _attempt_dir_name(job))
        publish = [output_path.name] if output_file else []
        if recipe_saved:
            publish.append(RECIPE_DIR)
        with self.engine.begin() as conn:
            res = conn.execute(
                text(
                    f"""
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
                    WHERE {_HELD_BY_CLAIM}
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
                    **self._claim_params(job),
                },
            )
            won = bool(res.rowcount)
            # An edit holds no credits and never touches the wallet (D-106).
            if won and not job.get("edited_from_id"):
                self._settle(conn, job, "capture")
            if won:
                # Last, while the job row is still locked: no other attempt can publish now, and
                # an error here undoes the completion and the charge.
                _publish(output_path.parent, self.settings.youtube_dir / job["id"], publish)
        if not won:
            self._delete_upload(output_key)
        return won

    def _delete_upload(self, key: str | None) -> None:
        """Remove this attempt's own upload after it lost the job. A leftover is only storage."""
        if key is None:
            return
        try:
            _build_s3_client(self.settings.s3_region).delete_object(
                Bucket=self.settings.s3_bucket, Key=key
            )
        except Exception:
            log.exception("Could not delete the unused upload %s", key)

    def _owns(self, job: dict[str, Any]) -> bool:
        """Whether this claim still holds the job (its lease was not taken over)."""
        with self.engine.connect() as conn:
            held = conn.execute(
                text(f"SELECT 1 FROM youtube_jobs WHERE {_HELD_BY_CLAIM}"),
                self._claim_params(job),
            ).first()
        return held is not None

    def _fail_job(self, job: dict[str, Any], error: str, *, capture_charge: bool) -> bool:
        """Mark the job failed and settle its hold in one transaction. False, with nothing
        changed, when this claim no longer holds the job."""
        now = datetime.now(timezone.utc)
        with self.engine.begin() as conn:
            res = conn.execute(
                text(
                    f"""
                    UPDATE youtube_jobs
                    SET status = 'failed',
                        credits_captured = :captured,
                        needs_review = :needs_review,
                        worker_id = NULL,
                        lease_expires_at = NULL,
                        error = :error,
                        updated_at = :now
                    WHERE {_HELD_BY_CLAIM}
                    """
                ),
                {
                    "captured": capture_charge,
                    "needs_review": capture_charge,
                    "error": error[:1000],
                    "now": now,
                    **self._claim_params(job),
                },
            )
            if not res.rowcount:
                return False
            if job.get("edited_from_id"):
                return True  # an edit holds no credits and never touches the wallet (D-106)
            self._settle_or_flag(conn, job, "capture" if capture_charge else "release")
        return True

    def run_once(self) -> bool:
        """Do one piece of work: a single video or one task of a long one (D-111). They take
        turns, so that neither kind waits until the other has none left."""
        if self.long_only:
            return self.long.run_once()
        turns = [self._run_single, self.long.run_once]
        if self._long_first:
            turns.reverse()
        for turn in turns:
            if turn():
                self._long_first = turn == self._run_single
                return True
        return False

    def _run_single(self) -> bool:
        job = self.claim_next()
        if self.settings.ready_file is not None:
            self.settings.ready_file.touch()  # it can read the queue (D-109)
        if job is None:
            return False
        # Each attempt works in its own folder; the one that completes the job moves its video and
        # recipe up to the job's folder, where the backend and later edits read them.
        job_dir = self.settings.youtube_dir / job["id"]
        work_dir = job_dir / _attempt_dir_name(job)
        if job.get("edited_from_id"):
            # An edit starts from the original video's recipe (D-106).
            job["edit_source"] = self._load_job(str(job["edited_from_id"]))
        done = threading.Event()

        def heartbeat() -> None:
            interval = max(10.0, self.settings.lease_seconds / 3.0)
            while not done.wait(interval):
                try:
                    if not self._renew_lease(job):
                        log.warning(
                            "youtube %s | attempt %s no longer holds this job; its result will "
                            "not be used",
                            job["id"],
                            job["attempts"],
                        )
                        return
                except Exception:
                    log.exception("Failed to renew lease for %s", job["id"])

        hb = threading.Thread(target=heartbeat, daemon=True)
        hb.start()
        started = time.monotonic()
        progress = JobProgress(self.engine, job["id"], self.worker_id, attempt=int(job["attempts"]))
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
                # The video stays unless it is in S3; a recipe stays for later edits (D-106).
                keep = set() if self.settings.s3_bucket else {outcome.output_path.name}
                if outcome.recipe_saved:
                    keep.add(RECIPE_DIR)
                _clean_work_dir(job_dir, keep=keep)
                log.info(
                    "youtube %s | [5/5] completed in %.0fs, cost $%.4f",
                    job["id"],
                    time.monotonic() - started,
                    outcome.actual_cost_usd,
                )
            else:
                self._discard_attempt(job, work_dir)
        except Exception as exc:
            progress.close()
            log.exception(
                "youtube %s | FAILED after %.0fs: %s", job["id"], time.monotonic() - started, exc
            )
            # The reason is in the FAILED log line; never store raw render output for customers.
            failed = self._fail_job(
                job,
                str(exc)
                if isinstance(exc, RecipeMissing)
                else ("We could not render this video. Please try again."),
                # An edit is free and makes no paid call (D-104, D-106).
                capture_charge=(job.get("tier") == "premium" and not job.get("edited_from_id")),
            )
            # Only the claim that failed the job may delete its folder: the job may already be
            # completed, or another worker may be making the same video.
            if failed:
                _clean_work_dir(job_dir, keep=set())
            else:
                self._discard_attempt(job, work_dir)
        finally:
            done.set()
            hb.join(timeout=2)
        return True

    def _discard_attempt(self, job: dict[str, Any], work_dir: Path) -> None:
        """This attempt's result is not used: delete its own folder and nothing else."""
        log.warning(
            "youtube %s | attempt %s no longer holds this job; nothing was changed",
            job["id"],
            job["attempts"],
        )
        _clean_work_dir(work_dir, keep=set())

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
        if self.settings.ready_file is not None:
            # A container that restarts keeps its files.
            self.settings.ready_file.unlink(missing_ok=True)
        while not self._stop.is_set():
            if time.monotonic() >= next_sweep:
                self.sweep()
                next_sweep = time.monotonic() + 3600
                if self._stop.is_set():
                    break  # told to stop during the cleanup: claim nothing more
            try:
                worked = self.run_once()
            except Exception:
                log.exception("Worker loop error")
                worked = False
            if not worked:
                self._stop.wait(self.settings.poll_interval_seconds)


def _attempt_dir_name(job: dict[str, Any]) -> str:
    return f"attempt-{int(job['attempts'])}"


def _publish(source: Path, target: Path, names: list[str]) -> None:
    """Move an attempt's finished files into the job's folder, replacing leftovers there."""
    target.mkdir(parents=True, exist_ok=True)
    for name in names:
        destination = target / name
        if destination.is_dir():
            shutil.rmtree(destination)
        (source / name).replace(destination)


def _clean_work_dir(work_dir: Path, *, keep: set[str]) -> None:
    """Delete a finished job's working files. `keep` names what stays: the video the backend
    serves from disk, and the recipe for later edits (D-106). An empty set deletes the whole
    folder (the job failed and the log line has the reason, or the video is in S3 and there is no
    recipe). Never fails the job: a leftover file is only disk."""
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


def queue_state(engine: Engine) -> tuple[int, int, set[str]]:
    """(queued jobs, active jobs, host names of the workers holding a job)."""
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                # A long video is its tasks, not its own row (D-111).
                "SELECT status, worker_id FROM youtube_jobs WHERE kind = 'single' AND status IN "
                "('queued','planning','assets_ready','rendering','uploading') "
                "UNION ALL SELECT status, worker_id FROM youtube_tasks "
                "WHERE status IN ('queued','running')"
            )
        ).all()
    active = [row.worker_id for row in rows if row.status != "queued"]
    hosts = {host for host in map(worker_host, active) if host}
    return len(rows) - len(active), len(active), hosts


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
            queued, active, busy_hosts = queue_state(engine)
            scaler.reconcile(queued_jobs=queued, active_jobs=active, busy_hosts=busy_hosts)
        except Exception:
            log.exception("Scaler reconciliation tick failed")
        stop_event.wait(5.0)


def log_hyperframes_version() -> None:
    """Log the version that OpenMontage's plain `npx hyperframes` runs (D-110). `--offline`: a look
    at the version must never download one. Never stops the worker."""
    try:
        npx = shutil.which("npx")
        if npx is None:
            raise OSError("npx not found")
        proc = subprocess.run(
            [npx, "--offline", "hyperframes", "--version"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("HyperFrames version: unknown (%s)", exc)
        return
    version = proc.stdout.strip()
    if proc.returncode != 0 or not version:
        reason = proc.stderr.strip()[:200] or "no output"
        log.warning("HyperFrames version: unknown (exit %d: %s)", proc.returncode, reason)
        return
    log.info("HyperFrames version: %s", version)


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
    parser.add_argument("--long-only", action="store_true", help="Do only the tasks of long videos")
    parser.add_argument(
        "--parallel",
        type=int,
        default=1,
        choices=range(1, 5),
        help="Pieces of work done at the same time; renders still take turns",
    )
    args = parser.parse_args(argv)
    settings = WorkerSettings()
    stop_event = threading.Event()

    if args.scaler:
        signal.signal(signal.SIGTERM, lambda *_: stop_event.set())
        signal.signal(signal.SIGINT, lambda *_: stop_event.set())
        run_scaler(settings, stop_event=stop_event)
        return 0

    # Each has its own worker id, so they claim work like separate workers do.
    workers = [StandaloneWorker(settings, long_only=args.long_only) for _ in range(args.parallel)]

    def stop(*_: Any) -> None:
        for worker in workers:
            worker.request_stop()

    log.info("%s", claude_credential_note(os.environ))
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    log_hyperframes_version()
    for worker in workers[1:]:
        threading.Thread(target=worker.run_forever, name=worker.worker_id).start()
    workers[0].run_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
