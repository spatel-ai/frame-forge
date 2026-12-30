"""Long videos (D-111): one parent `youtube_jobs` row and its `youtube_tasks`.

The parent is the only thing the customer pays for: its one credit hold is captured by the merge
that delivers the video, or released here or by the worker when the video cannot be made. No task
ever reaches the wallet. The tasks themselves are done by `openmontage_worker/long_tasks.py`.

Lock order, here and in the worker: the parent row first, then its tasks. Only a claim takes a
task alone, and it never waits (`SKIP LOCKED`).
"""

from __future__ import annotations

import math
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection, Row, Table, select, update

from .db import (
    CANCELLED,
    FAILED,
    FINISHED_STATUSES,
    LONG,
    QUEUED,
    RENDERING,
    YouTubeJobConflict,
    YouTubeJobStore,
    _now,
    _to_dict,
)
from .models import YouTubeJob, YouTubeTask
from .schemas import LongSegmentOut, LongStage, LongVideoSummaryOut

_jobs: Table = YouTubeJob.__table__  # type: ignore[assignment]
_tasks: Table = YouTubeTask.__table__  # type: ignore[assignment]

OPEN_TASKS = ("queued", "running")
# A regeneration may pay for a new animation, so the tries of one segment have an end.
MAX_SEGMENT_ATTEMPTS = 6
# The voice speaks about this many characters a second. Only used to estimate a script's length
# before the credits are held; the finished video can be a little shorter or longer.
CHARS_PER_SECOND = 14

ReleaseStepFor = Callable[[dict[str, Any]], Callable[[Connection], object]]

GAVE_UP_MESSAGE = "We could not finish this video. Your credits were returned."
EXPIRED_MESSAGE = (
    "A part of this video failed and was not made again in time. Your credits were returned."
)
INTERRUPTED_MESSAGE = "This part took too long and was stopped."


def estimated_seconds(script: str) -> int:
    """The length to charge for: the script's estimated speaking time, in full half minutes."""
    return 30 * max(1, math.ceil(len(script) / CHARS_PER_SECOND / 30))


def can_cancel(job: dict[str, Any]) -> bool:
    """Until the video is finished, also while its parts are made (owner, D-116). All credits go
    back, because the customer gets no video."""
    return job["status"] not in FINISHED_STATUSES


def segments_out(job: dict[str, Any], tasks: list[dict[str, Any]]) -> list[LongSegmentOut]:
    """The segments in the story's order, with the title and times from the manifest."""
    planned = {int(s["index"]): s for s in (job.get("plan_json") or {}).get("segments") or []}
    fps = int((job.get("plan_json") or {}).get("fps") or 30)
    names = {"queued": "waiting", "running": "rendering"}
    out = []
    for task in tasks:
        if task["kind"] != "segment":
            continue
        index = int(task["segment_index"])
        spec = planned.get(index, {})
        out.append(
            LongSegmentOut(
                index=index,
                title=str(spec.get("title") or f"Part {index}"),
                status=names.get(task["status"], task["status"]),
                attempts=task["attempts"],
                start_seconds=round(int(spec.get("start_frame") or 0) / fps, 2),
                duration_seconds=round(int(spec.get("frame_count") or 0) / fps, 2),
                error=task["error"] if task["status"] == "failed" else None,
                can_regenerate=(
                    job["status"] == RENDERING
                    and task["status"] == "failed"
                    and task["attempts"] < MAX_SEGMENT_ATTEMPTS
                ),
            )
        )
    return out


def summary_out(job: dict[str, Any], tasks: list[dict[str, Any]]) -> LongVideoSummaryOut:
    """The whole group in one line: where it is, and how far."""
    segments = [t["status"] for t in tasks if t["kind"] == "segment"]
    done, failed = segments.count("completed"), segments.count("failed")
    merging = any(t["kind"] == "merge" and t["status"] in OPEN_TASKS for t in tasks)
    stage: LongStage
    if job["status"] in ("completed", "failed", "cancelled"):
        stage = job["status"]
    elif merging:
        stage = "merging"
    elif failed:
        stage = "needs_attention"
    elif segments:
        stage = "rendering"
    else:
        stage = "waiting" if job["status"] == QUEUED else "planning"
    # Planning is worth 5 %, the segments 85 % and the merge the rest.
    percent = {"completed": 100, "waiting": 0, "planning": 2}.get(stage)
    if percent is None:
        percent = 5 + round(85 * done / len(segments)) if segments else 0
    return LongVideoSummaryOut(
        stage=stage,
        segments_total=len(segments),
        segments_completed=done,
        segments_failed=failed,
        progress_percent=percent,
        can_cancel=can_cancel(job),
    )


def _task_dict(row: Row) -> dict[str, Any]:
    return dict(row._mapping)


class LongVideoStore:
    """The backend's side of the tasks: reading them, and everything no worker decides."""

    def __init__(self, jobs: YouTubeJobStore) -> None:
        self.jobs = jobs
        self.engine = jobs.engine

    def tasks(self, job_id: str) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            return self._tasks(conn, job_id)

    def _tasks(self, conn: Connection, job_id: str) -> list[dict[str, Any]]:
        rows = conn.execute(
            select(_tasks)
            .where(_tasks.c.job_id == job_id)
            .order_by(_tasks.c.segment_index.asc().nulls_first(), _tasks.c.created_at)
        )
        return [_task_dict(r) for r in rows]

    def _lock_owned(self, conn: Connection, job_id: str, user_id: str) -> dict[str, Any] | None:
        row = conn.execute(
            select(_jobs)
            .where(_jobs.c.id == job_id, _jobs.c.user_id == user_id, _jobs.c.kind == LONG)
            .with_for_update()
        ).first()
        return _to_dict(row) if row else None

    def _end(
        self,
        conn: Connection,
        job: dict[str, Any],
        status: str,
        error: str | None,
        release_step_for: ReleaseStepFor,
    ) -> None:
        """End the group without a video, in the caller's transaction: stop the open tasks and
        return the parent's credits. A worker still on a task loses it and changes nothing."""
        now = _now()
        conn.execute(
            update(_tasks)
            .where(_tasks.c.job_id == job["id"], _tasks.c.status.in_(OPEN_TASKS))
            .values(
                status="cancelled",
                worker_id=None,
                lease_expires_at=None,
                finished_at=now,
                updated_at=now,
            )
        )
        conn.execute(
            update(_jobs)
            .where(_jobs.c.id == job["id"])
            .values(status=status, error=error, updated_at=now)
        )
        self.jobs.settle_or_flag(conn, job, release_step_for(job))

    def cancel(
        self, job_id: str, user_id: str, release_step_for: ReleaseStepFor
    ) -> dict[str, Any] | None:
        """Give up a long video and return its credits; None when it is not found. A cancelled
        one is returned as it is."""
        with self.engine.begin() as conn:
            job = self._lock_owned(conn, job_id, user_id)
            if job is None:
                return None
            if job["status"] != CANCELLED:
                if not can_cancel(job):
                    raise YouTubeJobConflict(
                        "This video is already finished, so it can no longer be cancelled."
                    )
                self._end(conn, job, CANCELLED, None, release_step_for)
        return self.jobs.get(job_id)

    def regenerate(self, job_id: str, user_id: str, index: int) -> bool:
        """Queue one failed segment again, and nothing else. False when there is no such
        segment. The parent's hold stays as it is: a regeneration is free."""
        with self.engine.begin() as conn:
            job = self._lock_owned(conn, job_id, user_id)
            if job is None:
                return False
            row = conn.execute(
                select(_tasks)
                .where(
                    _tasks.c.job_id == job_id,
                    _tasks.c.kind == "segment",
                    _tasks.c.segment_index == index,
                )
                .with_for_update()
            ).first()
            if row is None:
                return False
            task = _task_dict(row)
            if job["status"] != RENDERING or task["status"] != "failed":
                raise YouTubeJobConflict("Only a failed part of an unfinished video can be redone.")
            if task["attempts"] >= MAX_SEGMENT_ATTEMPTS:
                raise YouTubeJobConflict(
                    "This part has failed too many times. Cancel the video to get your credits "
                    "back."
                )
            conn.execute(
                update(_tasks)
                .where(_tasks.c.id == task["id"])
                .values(
                    status="queued",
                    max_attempts=task["attempts"] + 1,
                    error=None,
                    error_detail=None,
                    finished_at=None,
                    updated_at=_now(),
                )
            )
        return True

    def recover_expired_tasks(self, release_step_for: ReleaseStepFor) -> int:
        """Take back tasks whose worker died. Each is its own transaction, so one bad row never
        stops the others."""
        with self.engine.connect() as conn:
            expired = conn.execute(
                select(_tasks.c.id, _tasks.c.job_id).where(
                    _tasks.c.status == "running", _tasks.c.lease_expires_at < _now()
                )
            ).all()
        return sum(self._recover_one(t.id, t.job_id, release_step_for) for t in expired)

    def _recover_one(self, task_id: str, job_id: str, release_step_for: ReleaseStepFor) -> bool:
        with self.engine.begin() as conn:
            now = _now()
            parent = conn.execute(
                select(_jobs).where(_jobs.c.id == job_id).with_for_update(skip_locked=True)
            ).first()
            if parent is None:
                return False
            row = conn.execute(
                select(_tasks)
                .where(
                    _tasks.c.id == task_id,
                    _tasks.c.status == "running",
                    _tasks.c.lease_expires_at < now,
                )
                .with_for_update(skip_locked=True)
            ).first()
            if row is None:
                return False
            task, job = _task_dict(row), _to_dict(parent)
            again = task["attempts"] < task["max_attempts"]
            conn.execute(
                update(_tasks)
                .where(_tasks.c.id == task_id)
                .values(
                    status="queued" if again else "failed",
                    worker_id=None,
                    lease_expires_at=None,
                    error=None if again else INTERRUPTED_MESSAGE,
                    error_detail="the worker's lease expired",
                    finished_at=None if again else now,
                    updated_at=now,
                )
            )
            # A failed segment waits for the customer; nothing can be done without a plan or a
            # merge.
            if not again and task["kind"] != "segment":
                self._end(conn, job, FAILED, GAVE_UP_MESSAGE, release_step_for)
        return True

    def expire_waiting_groups(self, hours: float, release_step_for: ReleaseStepFor) -> list[str]:
        """End groups whose failed segment nobody regenerated for `hours`, so a hold cannot stay
        forever. Returns their ids."""
        cutoff = _now() - timedelta(hours=hours)
        with self.engine.connect() as conn:
            ids = list(
                conn.execute(
                    select(_tasks.c.job_id)
                    .join(_jobs, _jobs.c.id == _tasks.c.job_id)
                    .where(
                        _jobs.c.status == RENDERING,
                        _tasks.c.status == "failed",
                        _tasks.c.finished_at < cutoff,
                    )
                    .distinct()
                ).scalars()
            )
        ended = []
        for job_id in ids:
            with self.engine.begin() as conn:
                row = conn.execute(
                    select(_jobs)
                    .where(_jobs.c.id == job_id, _jobs.c.status == RENDERING)
                    .with_for_update(skip_locked=True)
                ).first()
                if row is None:
                    continue
                tasks = self._tasks(conn, job_id)
                failed: list[datetime] = [
                    t["finished_at"] for t in tasks if t["status"] == "failed"
                ]
                if (
                    not failed
                    or max(failed) >= cutoff
                    or any(t["status"] in OPEN_TASKS for t in tasks)
                ):
                    continue
                self._end(conn, _to_dict(row), FAILED, EXPIRED_MESSAGE, release_step_for)
                ended.append(job_id)
        return ended
