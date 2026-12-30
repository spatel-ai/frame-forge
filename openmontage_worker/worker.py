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
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, text

from .atelier import media_duration_seconds
from .claude_auth import claude_credential_note
from .claude_cli import is_limit
from .config import WorkerSettings
from .long_video import JOIN_PAUSE_SECONDS, concat_command, is_long, plan_long_video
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


# Shown on the video's card while Claude's usage limit pauses it (D-110).
PAUSE_MESSAGE = (
    "Paused: Claude's usage limit was reached. Add Claude credits or wait for the limit to "
    "reset, then press Continue. Your credits are still held."
)


def part_times(parts: list[Path]) -> list[dict[str, float]]:
    """Where each part sits in the joined video (D-109 Making-of page): its start and end, the
    pause after it left out."""
    times: list[dict[str, float]] = []
    start = 0.0
    for path in parts:
        end = start + media_duration_seconds(path)
        times.append({"start": round(start, 3), "end": round(end, 3)})
        start = end + JOIN_PAUSE_SECONDS
    return times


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
        with self.engine.begin() as conn:
            res = conn.execute(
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
                    WHERE id = :job_id AND worker_id = :worker_id
                      AND status NOT IN ('completed', 'failed', 'cancelled')
                    """
                ),
                {
                    "captured": capture_charge,
                    "needs_review": capture_charge,
                    "error": error[:1000],
                    "now": now,
                    "job_id": job["id"],
                    "worker_id": self.worker_id,
                },
            )
            # Compare-and-set: a job this worker no longer holds, or one already finished, is
            # left alone, so its credits are never released or captured twice.
            if not res.rowcount:
                return
            self._settle_hold(conn, job, capture_charge=capture_charge, now=now)

    def _settle_hold(
        self, conn: Any, job: dict[str, Any], *, capture_charge: bool, now: datetime
    ) -> None:
        """Release (or, for a premium failure, capture) the job's held credits, in the caller's
        transaction, after the caller's compare-and-set changed the job."""
        ref_id = f"{job['id']}#1"
        if job.get("edited_from_id") or job.get("parent_id"):
            return  # an edit or a part holds no credits and never touches the wallet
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

    # ---- long videos made in parts (D-108) ----------------------------------------------------

    def _parts_dir(self, parent_id: str) -> Path:
        return self.settings.youtube_dir / parent_id / "parts"

    def _start_parts(self, job: dict[str, Any], planned: dict[str, Any]) -> bool:
        """Queue the planned parts and let the long video wait in `parts` with no worker, in
        one transaction. False when this worker no longer holds the video."""
        now = datetime.now(timezone.utc)
        parts = planned["parts"]
        agent_mode = str(job.get("mode") or "standard") in ("studio", "cinematic")
        with self.engine.begin() as conn:
            res = conn.execute(
                text(
                    """
                    UPDATE youtube_jobs
                    SET status = 'parts', part_count = :count, plan_json = :plan,
                        worker_id = NULL, lease_expires_at = NULL, updated_at = :now
                    WHERE id = :id AND worker_id = :worker_id AND status = 'rendering'
                    """
                ),
                {
                    "count": len(parts),
                    "plan": json.dumps(planned["plan"]),
                    "now": now,
                    "id": job["id"],
                    "worker_id": self.worker_id,
                },
            )
            if not res.rowcount:
                return False
            for part in parts:
                if agent_mode:
                    # The agent speaks exactly this part's words (it skips writing its own).
                    part_plan_json: dict[str, Any] = {
                        "author_mode": "agent",
                        "title": planned["plan"].get("title") or "",
                        "narration": part["narration"],
                    }
                else:
                    part_plan_json = {
                        "language": job.get("language"),
                        "scenes": part["scenes"],
                        "narration": part["narration"],
                    }
                conn.execute(
                    text(
                        """
                        INSERT INTO youtube_jobs
                            (id, user_id, status, tier, pipeline, mode, language, prompt,
                             target_duration_seconds, credits_held, estimated_cost_usd,
                             plan_json, parent_id, part_index, part_plan, created_at, updated_at)
                        VALUES
                            (:id, :user_id, 'queued', :tier, :pipeline, :mode, :language, :prompt,
                             :seconds, 0, 0, :plan_json, :parent_id, :idx, :part_plan,
                             :created, :created)
                        """
                    ),
                    {
                        "id": uuid.uuid4().hex,
                        "user_id": job["user_id"],
                        "tier": job.get("tier") or "standard",
                        "pipeline": job.get("pipeline") or "animated-explainer",
                        "mode": job.get("mode") or "standard",
                        "language": job.get("language") or "English",
                        "prompt": job.get("prompt") or "",
                        "seconds": max(1, round(float(part["seconds"]))),
                        "plan_json": json.dumps(part_plan_json),
                        "parent_id": job["id"],
                        "idx": part["index"],
                        "part_plan": json.dumps(
                            {
                                "note": part["note"],
                                "scenes": part["scenes"],
                                "kit": part.get("kit") or "",
                            }
                        ),
                        # In order, so the queue hands parts out first to last.
                        "created": now + timedelta(microseconds=part["index"]),
                    },
                )
        return True

    def _complete_part(self, job: dict[str, Any], output_path: Path) -> bool:
        """Mark the part done and keep its video for the join. Parts never touch the wallet and
        are never uploaded. A worker that lost the part to another leaves everything alone."""
        dest = self._parts_dir(str(job["parent_id"])) / f"p{int(job['part_index']):03d}.mp4"
        with self.engine.begin() as conn:
            res = conn.execute(
                text(
                    """
                    UPDATE youtube_jobs
                    SET status = 'completed', output_file = :out, worker_id = NULL,
                        lease_expires_at = NULL, updated_at = :now
                    WHERE id = :id AND worker_id = :worker_id
                      AND status NOT IN ('completed', 'failed', 'cancelled')
                    """
                ),
                {
                    "out": dest.name,
                    "now": datetime.now(timezone.utc),
                    "id": job["id"],
                    "worker_id": self.worker_id,
                },
            )
            if not res.rowcount:
                return False
            # Inside the transaction: if the move fails the part is not marked done.
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(output_path), dest)
        return True

    def _fail_part(self, job: dict[str, Any]) -> None:
        """A failed part is queued once more; a second failure fails it (the long video then
        fails in check_parent). No wallet step: a part holds nothing."""
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    UPDATE youtube_jobs
                    SET status = CASE WHEN render_attempts < 1 THEN 'queued' ELSE 'failed' END,
                        render_attempts = render_attempts + 1,
                        worker_id = NULL, lease_expires_at = NULL,
                        error = 'This part could not be made.', updated_at = :now
                    WHERE id = :id AND worker_id = :worker_id
                      AND status NOT IN ('completed', 'failed', 'cancelled')
                    """
                ),
                {"now": datetime.now(timezone.utc), "id": job["id"], "worker_id": self.worker_id},
            )

    def _parent_status(self, parent_id: str) -> str | None:
        """The status of a part's long video: `parts` while it waits on its parts."""
        with self.engine.connect() as conn:
            status = conn.execute(
                text("SELECT status FROM youtube_jobs WHERE id = :id"), {"id": parent_id}
            ).scalar()
        return None if status is None else str(status)

    def _pause(self, job: dict[str, Any]) -> None:
        """Claude's usage limit was reached (D-110): pause the job instead of failing it. It
        gives back the start it used, keeps its credits held, and waits for Continue. A part
        pauses its long video too, with the parts still queued; finished parts stay."""
        now = datetime.now(timezone.utc)
        with self.engine.begin() as conn:
            paused = conn.execute(
                text(
                    """
                    UPDATE youtube_jobs
                    SET status = 'paused', attempts = GREATEST(attempts - 1, 0),
                        worker_id = NULL, lease_expires_at = NULL,
                        error = :error, updated_at = :now
                    WHERE id = :id AND worker_id = :worker_id
                      AND status NOT IN ('completed', 'failed', 'cancelled', 'paused')
                    """
                ),
                {
                    "now": now,
                    "id": job["id"],
                    "worker_id": self.worker_id,
                    "error": None if job.get("parent_id") else PAUSE_MESSAGE,
                },
            ).rowcount
            parent_id = job.get("parent_id")
            if paused and parent_id:
                self._pause_parent(conn, str(parent_id), now)
        log.warning("youtube %s | paused: Claude's usage limit was reached", job["id"])

    @staticmethod
    def _pause_parent(conn: Any, parent_id: str, now: datetime) -> None:
        conn.execute(
            text(
                "UPDATE youtube_jobs SET status = 'paused', error = :error, updated_at = :now "
                "WHERE id = :id AND status = 'parts'"
            ),
            {"error": PAUSE_MESSAGE, "now": now, "id": parent_id},
        )
        conn.execute(
            text(
                "UPDATE youtube_jobs SET status = 'paused', updated_at = :now "
                "WHERE parent_id = :id AND status = 'queued'"
            ),
            {"now": now, "id": parent_id},
        )

    def _drop_part(self, job: dict[str, Any]) -> None:
        """A part whose long video already failed is cancelled, not made (no Claude, no voice)."""
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE youtube_jobs SET status = 'cancelled', worker_id = NULL, "
                    "lease_expires_at = NULL, updated_at = :now "
                    "WHERE id = :id AND worker_id = :worker_id"
                ),
                {"now": datetime.now(timezone.utc), "id": job["id"], "worker_id": self.worker_id},
            )

    def check_parent(self, parent_id: str) -> bool:
        """Settle a long video waiting in `parts`: when a part has failed for good, fail it and
        return its credits once; when every part is done, claim it and join it. True when this
        call joined and completed the video."""
        now = datetime.now(timezone.utc)
        with self.engine.begin() as conn:
            parent = (
                conn.execute(
                    text("SELECT * FROM youtube_jobs WHERE id = :id FOR UPDATE"),
                    {"id": parent_id},
                )
                .mappings()
                .first()
            )
            if parent is None or parent["status"] != "parts":
                return False
            counts: dict[str, int] = dict(
                conn.execute(
                    text(
                        "SELECT status, count(*) FROM youtube_jobs WHERE parent_id = :id "
                        "GROUP BY status"
                    ),
                    {"id": parent_id},
                ).all()
            )
            if counts.get("failed", 0) or counts.get("cancelled", 0):
                conn.execute(
                    text(
                        """
                        UPDATE youtube_jobs
                        SET status = 'failed', worker_id = NULL, lease_expires_at = NULL,
                            error = 'We could not make this video. Your credits were returned.',
                            updated_at = :now
                        WHERE id = :id AND status = 'parts'
                        """
                    ),
                    {"now": now, "id": parent_id},
                )
                self._settle_hold(conn, dict(parent), capture_charge=False, now=now)
                conn.execute(
                    text(
                        "UPDATE youtube_jobs SET status = 'cancelled', updated_at = :now "
                        "WHERE parent_id = :id AND status = 'queued'"
                    ),
                    {"now": now, "id": parent_id},
                )
                log.info("youtube %s | long video failed: a part failed twice", parent_id)
                failed = True
            elif counts.get("completed", 0) == int(parent["part_count"] or -1):
                conn.execute(
                    text(
                        """
                        UPDATE youtube_jobs
                        SET status = 'assembling', worker_id = :worker_id,
                            lease_expires_at = :lease, updated_at = :now
                        WHERE id = :id AND status = 'parts'
                        """
                    ),
                    {
                        "worker_id": self.worker_id,
                        "lease": now + timedelta(seconds=self.settings.lease_seconds),
                        "now": now,
                        "id": parent_id,
                    },
                )
                failed = False
            else:
                return False
        if failed:
            shutil.rmtree(self._parts_dir(parent_id), ignore_errors=True)
            return False
        return self._join(dict(parent))

    def _join(self, parent: dict[str, Any]) -> bool:
        """Join the parts into the long video, save it like any video and capture its credits
        once (in _complete_job). A failed join fails the video and returns its credits."""
        parent_dir = self.settings.youtube_dir / parent["id"]
        parts = sorted(self._parts_dir(parent["id"]).glob("p*.mp4"))
        output = parent_dir / "final.mp4"
        progress = JobProgress(
            self.engine, parent["id"], self.worker_id, initial=parent.get("progress")
        )
        progress("Joining the parts")
        started = time.monotonic()
        joined = threading.Event()

        def heartbeat() -> None:
            while not joined.wait(max(10.0, self.settings.lease_seconds / 3.0)):
                try:
                    self._renew_lease(parent["id"])
                except Exception:
                    log.exception("Failed to renew lease for %s", parent["id"])

        hb = threading.Thread(target=heartbeat, daemon=True)
        hb.start()
        try:
            if len(parts) != int(parent["part_count"] or 0):
                raise RuntimeError(
                    f"{len(parts)} part videos found, {parent['part_count']} expected"
                )
            argv = concat_command(parts, parent_dir / "parts.txt", output)
            subprocess.run(argv, check=True, capture_output=True, timeout=1800)
            progress("Saving the video")
            progress.close()
            plan = {**(parent.get("plan_json") or {}), "part_times": part_times(parts)}
            done = self._complete_job(parent, output, 0.0, plan_json=plan)
        except Exception as exc:
            progress.close()
            log.exception("youtube %s | joining the parts FAILED: %s", parent["id"], exc)
            owned = self._owns(parent["id"])
            self._fail_job(
                parent, "We could not render this video. Please try again.", capture_charge=False
            )
            if owned:  # after a lost lease another worker may be joining in this folder
                _clean_work_dir(parent_dir, keep=set())
            return False
        finally:
            joined.set()
            hb.join(timeout=2)
        if not done:  # another worker took the join over; its files are its own
            return False
        keep = set() if self.settings.s3_bucket else {output.name}
        _clean_work_dir(parent_dir, keep=keep)
        log.info(
            "youtube %s | long video joined from %d parts in %.0fs",
            parent["id"],
            len(parts),
            time.monotonic() - started,
        )
        return done

    def sweep_parents(self) -> None:
        """Settle every long video waiting on its parts (a worker may have died between the last
        part and the join, or recovery may have failed a part)."""
        with self.engine.connect() as conn:
            ids = (
                conn.execute(
                    text("SELECT id FROM youtube_jobs WHERE status = 'parts' ORDER BY created_at")
                )
                .scalars()
                .all()
            )
        for parent_id in ids:
            try:
                self.check_parent(str(parent_id))
            except Exception:
                log.exception("Checking long video %s failed", parent_id)

    def run_once(self) -> bool:
        job = self.claim_next()
        if job is None:
            self.sweep_parents()
            return False
        work_dir = self.settings.youtube_dir / job["id"]
        if job.get("parent_id"):
            parent_status = self._parent_status(str(job["parent_id"]))
            if parent_status == "paused":
                # Its long video is paused (D-110): the part waits with it for Continue.
                self._pause(job)
                return True
            if parent_status != "parts":
                self._drop_part(job)
                return True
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
            if is_long(job):
                # A long video (D-108): plan it once and queue its parts; no video yet.
                planned = plan_long_video(job, self.settings, progress)
                progress(f"Making {len(planned['parts'])} parts")
                progress.close()
                self._start_parts(job, planned)
                log.info(
                    "youtube %s | long video planned into %d parts in %.0fs",
                    job["id"],
                    len(planned["parts"]),
                    time.monotonic() - started,
                )
                return True
            outcome = render_youtube_job(job, work_dir, self.settings, progress)
            if job.get("parent_id"):
                progress.close()
                if self._complete_part(job, outcome.output_path):
                    _clean_work_dir(work_dir, keep=set())
                log.info(
                    "youtube %s | part %s of %s done in %.0fs",
                    job["id"],
                    job.get("part_index"),
                    job["parent_id"],
                    time.monotonic() - started,
                )
                done.set()
                self.check_parent(str(job["parent_id"]))
                return True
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
            if is_limit(exc) and not job.get("edited_from_id"):
                # Out of Claude's limit (D-110): pause, never fail. The interrupted work starts
                # again after Continue; finished parts stay.
                self._pause(job)
                if owned:
                    _clean_work_dir(work_dir, keep=set())
                return True
            if job.get("parent_id"):
                self._fail_part(job)
                if owned:
                    _clean_work_dir(work_dir, keep=set())
                self.check_parent(str(job["parent_id"]))
                return True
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
        next_sweep = next_parents = 0.0
        while not self._stop.is_set():
            if time.monotonic() >= next_sweep:
                self.sweep()
                next_sweep = time.monotonic() + 3600
            if time.monotonic() >= next_parents:
                # Long videos are settled even while the queue is busy (D-108).
                self.sweep_parents()
                next_parents = time.monotonic() + 60
            try:
                worked = self.run_once()
            except Exception:
                log.exception("Worker loop error")
                worked = False
            if not worked:
                self._stop.wait(self.settings.poll_interval_seconds)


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
                        "WHERE status IN "
                        "('planning','assets_ready','rendering','uploading','assembling')"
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
