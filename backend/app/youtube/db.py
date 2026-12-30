"""PostgreSQL durable job queue and store for `youtube_jobs`."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Connection,
    Engine,
    Row,
    Table,
    and_,
    func,
    insert,
    or_,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError

from .models import YouTubeJob

QUEUED = "queued"
PLANNING = "planning"
ASSETS_READY = "assets_ready"
RENDERING = "rendering"
UPLOADING = "uploading"
COMPLETED = "completed"
FAILED = "failed"
CANCELLED = "cancelled"
# A long video waiting on its parts, then being joined by one worker (D-108).
PARTS = "parts"
ASSEMBLING = "assembling"
# Out of Claude's usage limit: waits for Continue, its credits still held (D-110).
PAUSED = "paused"
# A job whose worker vanished (a shutdown, a crash) is queued again until it has been started
# this many times; a shutdown is not a failed try (D-110).
MAX_STARTS = 4

ACTIVE_STATUSES = (PLANNING, ASSETS_READY, RENDERING, UPLOADING)
# Statuses a video can be archived in (D-105).
FINISHED_STATUSES = (COMPLETED, FAILED, CANCELLED)

_jobs: Table = YouTubeJob.__table__  # type: ignore[assignment]
_TIMESTAMPS = frozenset(c.name for c in _jobs.c if c.name.endswith("_at"))
LedgerStep = Callable[[Connection], object]


class YouTubeJobConflict(Exception):
    """The job is in the wrong state for the action (archive an unfinished job, cancel one that
    has started). The message is safe to show the customer."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _to_dict(row: Row) -> dict[str, Any]:
    data = dict(row._mapping)
    for col in _TIMESTAMPS:
        val = data[col]
        if isinstance(val, datetime):
            data[col] = val.astimezone(timezone.utc).isoformat(timespec="seconds")
    for col in ("estimated_cost_usd", "actual_cost_usd"):
        if isinstance(data[col], Decimal):
            data[col] = float(data[col])
    return data


class YouTubeJobStore:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def create_with_hold(
        self,
        *,
        job_id: str,
        user_id: str,
        tier: str,
        pipeline: str,
        language: str,
        prompt: str,
        target_duration_seconds: int,
        credits_held: int,
        mode: str = "standard",
        estimated_cost_usd: float,
        plan_json: dict[str, Any] | None,
        hold_step: LedgerStep,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Insert a `queued` YouTube job and reserve credits in ONE transaction."""
        now = _now()
        try:
            with self.engine.begin() as conn:
                conn.execute(
                    insert(_jobs).values(
                        id=job_id,
                        user_id=user_id,
                        status=QUEUED,
                        tier=tier,
                        pipeline=pipeline,
                        mode=mode,
                        language=language,
                        prompt=prompt,
                        target_duration_seconds=target_duration_seconds,
                        credits_held=credits_held,
                        credits_captured=False,
                        estimated_cost_usd=Decimal(str(estimated_cost_usd)),
                        needs_review=False,
                        plan_json=plan_json,
                        idempotency_key=idempotency_key,
                        created_at=now,
                        updated_at=now,
                    )
                )
                hold_step(conn)
                row = conn.execute(select(_jobs).where(_jobs.c.id == job_id)).one()
            return _to_dict(row)
        except IntegrityError:
            if idempotency_key is not None:
                existing = self.get_by_idempotency_key(user_id, idempotency_key)
                if existing is not None:
                    return existing
            raise

    def create_edit(
        self,
        *,
        job_id: str,
        original: dict[str, Any],
        user_id: str,
        edit_request: dict[str, Any] | list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Queue a free edit of `original` (D-106): a new row that copies how the original was
        made, holds 0 credits and never touches the wallet. One edit of a video at a time: the
        original row is locked, so two requests at once cannot both pass the check."""
        now = _now()
        with self.engine.begin() as conn:
            conn.execute(select(_jobs.c.id).where(_jobs.c.id == original["id"]).with_for_update())
            busy = conn.execute(
                select(_jobs.c.id).where(
                    _jobs.c.edited_from_id == original["id"],
                    _jobs.c.status.in_((QUEUED, *ACTIVE_STATUSES)),
                )
            ).first()
            if busy is not None:
                raise YouTubeJobConflict(
                    "This video already has an edit in progress. Please wait until it is ready."
                )
            conn.execute(
                insert(_jobs).values(
                    id=job_id,
                    user_id=user_id,
                    status=QUEUED,
                    tier=original["tier"],
                    pipeline=original["pipeline"],
                    mode=original.get("mode") or "standard",
                    language=original["language"],
                    prompt=original["prompt"],
                    target_duration_seconds=original["target_duration_seconds"],
                    credits_held=0,
                    credits_captured=False,
                    estimated_cost_usd=Decimal("0"),
                    needs_review=False,
                    plan_json=None,
                    edited_from_id=original["id"],
                    edit_request=edit_request,
                    created_at=now,
                    updated_at=now,
                )
            )
            row = conn.execute(select(_jobs).where(_jobs.c.id == job_id)).one()
        return _to_dict(row)

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = conn.execute(select(_jobs).where(_jobs.c.id == job_id)).first()
        return _to_dict(row) if row else None

    def get_by_idempotency_key(self, user_id: str, key: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(_jobs).where(
                    _jobs.c.user_id == user_id,
                    _jobs.c.idempotency_key == key,
                )
            ).first()
        return _to_dict(row) if row else None

    def get_owned(self, job_id: str, user_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(_jobs).where(
                    _jobs.c.id == job_id, _jobs.c.user_id == user_id, _jobs.c.parent_id.is_(None)
                )
            ).first()
        return _to_dict(row) if row else None

    def set_archived(self, job_id: str, user_id: str, archived: bool) -> dict[str, Any] | None:
        """Archive or restore an owned finished job (D-105); None when it is not found.

        Archiving keeps the first archive time; nothing is ever deleted."""
        with self.engine.begin() as conn:
            row = conn.execute(
                select(_jobs)
                .where(
                    _jobs.c.id == job_id, _jobs.c.user_id == user_id, _jobs.c.parent_id.is_(None)
                )
                .with_for_update()
            ).first()
            if row is None:
                return None
            job = _to_dict(row)
            if job["status"] not in FINISHED_STATUSES:
                raise YouTubeJobConflict("Only a finished video can be archived.")
            if archived == (job["archived_at"] is not None):
                return job
            updated = conn.execute(
                update(_jobs)
                .where(
                    _jobs.c.id == job_id, _jobs.c.user_id == user_id, _jobs.c.parent_id.is_(None)
                )
                .values(archived_at=_now() if archived else None)
                .returning(_jobs)
            ).one()
        return _to_dict(updated)

    def cancel_owned(
        self, job_id: str, user_id: str, *, release_step: LedgerStep
    ) -> dict[str, Any] | None:
        """Cancel an owned `queued` or `paused` (D-110) job and return its held credits in the
        same transaction (D-105); None when it is not found. A cancelled job is returned as it
        is."""
        with self.engine.begin() as conn:
            row = conn.execute(
                select(_jobs)
                .where(
                    _jobs.c.id == job_id, _jobs.c.user_id == user_id, _jobs.c.parent_id.is_(None)
                )
                .with_for_update()
            ).first()
            if row is None:
                return None
            job = _to_dict(row)
            if job["status"] == CANCELLED:
                return job
            if job["status"] not in (QUEUED, PAUSED):
                raise YouTubeJobConflict(
                    "This video has already started, so it can no longer be cancelled."
                )
            updated = conn.execute(
                update(_jobs)
                .where(_jobs.c.id == job_id, _jobs.c.status == job["status"])
                .values(status=CANCELLED, error=None, updated_at=_now())
                .returning(_jobs)
            ).first()
            if updated is None:
                raise YouTubeJobConflict(
                    "This video has already started, so it can no longer be cancelled."
                )
            # A paused long video's unfinished parts are not made (D-110).
            conn.execute(
                update(_jobs)
                .where(_jobs.c.parent_id == job_id, _jobs.c.status.in_((QUEUED, PAUSED)))
                .values(status=CANCELLED, updated_at=_now())
            )
            if job.get("edited_from_id") is None:  # an edit holds nothing (D-106)
                release_step(conn)
        return _to_dict(updated)

    def continue_owned(self, job_id: str, user_id: str) -> dict[str, Any] | None:
        """Continue an owned paused job (D-110): a long video with parts waits on them again and
        its paused parts are queued; any other job is queued. None when it is not found."""
        now = _now()
        with self.engine.begin() as conn:
            row = conn.execute(
                select(_jobs)
                .where(
                    _jobs.c.id == job_id, _jobs.c.user_id == user_id, _jobs.c.parent_id.is_(None)
                )
                .with_for_update()
            ).first()
            if row is None:
                return None
            job = _to_dict(row)
            has_parts = job.get("part_count") is not None
            updated = conn.execute(
                update(_jobs)
                .where(_jobs.c.id == job_id, _jobs.c.status == PAUSED)
                .values(status=PARTS if has_parts else QUEUED, error=None, updated_at=now)
                .returning(_jobs)
            ).first()
            if updated is None:
                raise YouTubeJobConflict(
                    "This video is not paused, so there is nothing to continue."
                )
            if has_parts:
                conn.execute(
                    update(_jobs)
                    .where(_jobs.c.parent_id == job_id, _jobs.c.status == PAUSED)
                    .values(status=QUEUED, updated_at=now)
                )
        return _to_dict(updated)

    def list_for_user(
        self, user_id: str, *, archived: bool = False, limit: int = 50
    ) -> list[dict[str, Any]]:
        """The newest `limit` jobs of a user: the main list, or the archived ones (D-105). Two
        lists, so archived videos never push others out of reach, nor are pushed out."""
        archived_filter = (
            _jobs.c.archived_at.is_not(None) if archived else _jobs.c.archived_at.is_(None)
        )
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(_jobs)
                .where(_jobs.c.user_id == user_id, _jobs.c.parent_id.is_(None), archived_filter)
                .order_by(_jobs.c.created_at.desc(), _jobs.c.id.desc())
                .limit(limit)
            ).all()
        return [_to_dict(r) for r in rows]

    def queue_position(self, job: dict[str, Any]) -> int | None:
        """1-based queue position while `status == 'queued'`, else None."""
        if job["status"] != QUEUED:
            return None
        with self.engine.connect() as conn:
            created = conn.execute(
                select(_jobs.c.created_at).where(_jobs.c.id == job["id"])
            ).scalar_one_or_none()
            if created is None:
                return None
            ahead = conn.execute(
                select(func.count())
                .select_from(_jobs)
                .where(
                    _jobs.c.status == QUEUED,
                    or_(
                        _jobs.c.created_at < created,
                        and_(_jobs.c.created_at == created, _jobs.c.id < job["id"]),
                    ),
                )
            ).scalar_one()
        return int(ahead) + 1

    def queue_metrics(self) -> tuple[int, int]:
        """Return `(queued_count, active_count)` for the threshold autoscaler."""
        with self.engine.connect() as conn:
            queued = conn.execute(
                select(func.count()).select_from(_jobs).where(_jobs.c.status == QUEUED)
            ).scalar_one()
            active = conn.execute(
                select(func.count())
                .select_from(_jobs)
                .where(_jobs.c.status.in_((*ACTIVE_STATUSES, ASSEMBLING)))
            ).scalar_one()
        return int(queued), int(active)

    def list_parts(self, parent_id: str) -> list[dict[str, Any]]:
        """The parts of a long video, in order (D-109 Making-of page)."""
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(_jobs).where(_jobs.c.parent_id == parent_id).order_by(_jobs.c.part_index)
            ).all()
        return [_to_dict(r) for r in rows]

    def parts_done(self, parent_id: str) -> int:
        """How many parts of a long video are made (D-108)."""
        with self.engine.connect() as conn:
            done = conn.execute(
                select(func.count())
                .select_from(_jobs)
                .where(_jobs.c.parent_id == parent_id, _jobs.c.status == COMPLETED)
            ).scalar_one()
        return int(done)

    def claim_next_queued(self, worker_id: str, lease_seconds: int) -> dict[str, Any] | None:
        """Atomically claim the oldest `queued` job using `FOR UPDATE SKIP LOCKED`."""
        now = _now()
        lease_until = now + timedelta(seconds=lease_seconds)
        with self.engine.begin() as conn:
            candidate = conn.execute(
                select(_jobs.c.id)
                # The in-process worker never makes parts of a long video (D-108).
                .where(_jobs.c.status == QUEUED, _jobs.c.parent_id.is_(None))
                .order_by(_jobs.c.created_at.asc(), _jobs.c.id.asc())
                .limit(1)
                .with_for_update(skip_locked=True)
            ).scalar_one_or_none()
            if candidate is None:
                return None
            row = conn.execute(
                update(_jobs)
                .where(_jobs.c.id == candidate, _jobs.c.status == QUEUED)
                .values(
                    status=PLANNING,
                    worker_id=worker_id,
                    lease_expires_at=lease_until,
                    attempts=_jobs.c.attempts + 1,
                    updated_at=now,
                )
                .returning(_jobs)
            ).first()
        return _to_dict(row) if row else None

    def renew_lease(self, job_id: str, worker_id: str, lease_seconds: int) -> bool:
        now = _now()
        with self.engine.begin() as conn:
            res = conn.execute(
                update(_jobs)
                .where(
                    _jobs.c.id == job_id,
                    _jobs.c.worker_id == worker_id,
                    _jobs.c.status.in_(ACTIVE_STATUSES),
                )
                .values(
                    lease_expires_at=now + timedelta(seconds=lease_seconds),
                    updated_at=now,
                )
            )
            return res.rowcount > 0

    def transition(
        self,
        job_id: str,
        from_status: str | tuple[str, ...],
        to_status: str,
        *,
        ledger_step: LedgerStep | None = None,
        **fields: Any,
    ) -> bool:
        """Compare-and-set status update committed together with an optional ledger step."""
        statuses = (from_status,) if isinstance(from_status, str) else from_status
        now = _now()
        values = {**fields, "status": to_status, "updated_at": now}
        with self.engine.begin() as conn:
            res = conn.execute(
                update(_jobs)
                .where(_jobs.c.id == job_id, _jobs.c.status.in_(statuses))
                .values(**values)
            )
            if res.rowcount == 0:
                return False
            if ledger_step is not None:
                ledger_step(conn)
        return True

    def recover_expired_leases(
        self,
        *,
        capture_step_for: Callable[[dict[str, Any]], LedgerStep],
        release_step_for: Callable[[dict[str, Any]], LedgerStep],
        max_render_attempts: int = 2,
    ) -> int:
        """Reclaim jobs whose worker died past `lease_expires_at`."""
        now = _now()
        recovered = 0
        with self.engine.begin() as conn:
            expired = conn.execute(
                select(_jobs)
                .where(
                    _jobs.c.status.in_((*ACTIVE_STATUSES, ASSEMBLING)),
                    _jobs.c.lease_expires_at.is_not(None),
                    _jobs.c.lease_expires_at < now,
                )
                .with_for_update(skip_locked=True)
            ).all()
            for row in expired:
                job = _to_dict(row)
                if job["status"] == ASSEMBLING:
                    # The worker joining a long video's parts died (D-108). Wait on the parts
                    # again, so a worker joins it again: never back to the queue, which would
                    # plan the video a second time. The third time it fails.
                    if job["render_attempts"] < max_render_attempts:
                        conn.execute(
                            update(_jobs)
                            .where(_jobs.c.id == job["id"], _jobs.c.status == ASSEMBLING)
                            .values(
                                status=PARTS,
                                worker_id=None,
                                lease_expires_at=None,
                                render_attempts=job["render_attempts"] + 1,
                                updated_at=now,
                            )
                        )
                    else:
                        conn.execute(
                            update(_jobs)
                            .where(_jobs.c.id == job["id"], _jobs.c.status == ASSEMBLING)
                            .values(
                                status=FAILED,
                                worker_id=None,
                                lease_expires_at=None,
                                error="Video worker timed out repeatedly. Credits were released.",
                                updated_at=now,
                            )
                        )
                        release_step_for(job)(conn)
                    recovered += 1
                    continue
                # An edit is free and a part of a long video holds nothing (its long video
                # holds the credits): neither has a wallet step (D-106, D-108).
                is_edit = job.get("edited_from_id") is not None or job.get("parent_id") is not None
                # An edit makes no paid call and holds no credits (D-104, D-106).
                paid_risk = (
                    not is_edit
                    and job["tier"] == "premium"
                    and job["status"] in (ASSETS_READY, RENDERING)
                )
                if paid_risk:
                    conn.execute(
                        update(_jobs)
                        .where(_jobs.c.id == job["id"])
                        .values(
                            status=FAILED,
                            worker_id=None,
                            lease_expires_at=None,
                            credits_captured=True,
                            needs_review=True,
                            error=(
                                "Worker lease expired during a paid generation step; not retried "
                                "to prevent double charge. Flagged for review."
                            ),
                            updated_at=now,
                        )
                    )
                    if not is_edit:  # an edit or a part holds nothing (D-106, D-108)
                        capture_step_for(job)(conn)
                elif job["attempts"] < MAX_STARTS:
                    # The worker vanished (a shutdown or a crash): start it again. Not a failed
                    # try, so `render_attempts` stays (D-110).
                    conn.execute(
                        update(_jobs)
                        .where(_jobs.c.id == job["id"])
                        .values(
                            status=QUEUED,
                            worker_id=None,
                            lease_expires_at=None,
                            updated_at=now,
                        )
                    )
                else:
                    conn.execute(
                        update(_jobs)
                        .where(_jobs.c.id == job["id"])
                        .values(
                            status=FAILED,
                            worker_id=None,
                            lease_expires_at=None,
                            error=(
                                "The edit took too long and was stopped. Your original video "
                                "is unchanged; you can try the edit again."
                                if is_edit
                                else "Video worker timed out repeatedly. Credits were released."
                            ),
                            updated_at=now,
                        )
                    )
                    if not is_edit:  # an edit or a part holds nothing (D-106, D-108)
                        release_step_for(job)(conn)
                recovered += 1
        return recovered
