"""Backend scheduler: turns scheduled prompts into YouTube jobs at their set times (D-089).

Each tick picks schedules whose `next_run_at` has passed and, for run number N, calls the
existing `YouTubeService.enqueue` with idempotency key `sched-<id>-<N>`. The schedule then
advances with a compare-and-set on `runs_count`. Consequences:

- A crash between enqueue and advance re-runs the same key next tick and gets the same job back:
  no second credit hold (money rule 9).
- Two backend instances ticking together produce one job and one advance.
- After downtime a repeating schedule runs once, then skips to its next future slot; missed slots
  are not replayed (that could drain a wallet).

The job itself, its credit hold, planning (Claude CLI) and rendering are the normal YouTube path.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import Engine, Row, Table, delete, func, insert, select, update

from ..core.errors import ApiError
from .models import YouTubeSchedule
from .schemas import CreateYouTubeJobIn, CreateYouTubeScheduleIn, YouTubeScheduleOut
from .service import YouTubeService

log = logging.getLogger("avatar")

ACTIVE = "active"
COMPLETED = "completed"
FAILED = "failed"

_BATCH = 20
_schedules: Table = YouTubeSchedule.__table__  # type: ignore[assignment]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _to_dict(row: Row) -> dict[str, Any]:
    return dict(row._mapping)


def next_slot_after(previous: datetime, every_minutes: int, now: datetime) -> datetime:
    """First slot `previous + k * every` (k >= 1) that is later than `now`."""
    step = timedelta(minutes=every_minutes)
    candidate = previous + step
    if candidate > now:
        return candidate
    missed = int((now - previous) / step)
    candidate = previous + step * missed
    while candidate <= now:
        candidate += step
    return candidate


class YouTubeScheduleStore:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def create(self, user_id: str, payload: CreateYouTubeScheduleIn) -> dict[str, Any]:
        now = _now()
        values = {
            "id": uuid.uuid4().hex,
            "user_id": user_id,
            "status": ACTIVE,
            "prompt": payload.prompt,
            "language": payload.language,
            "pipeline": payload.pipeline,
            "tier": payload.tier,
            "mode": payload.mode,
            "target_duration_seconds": payload.target_duration_seconds,
            "next_run_at": payload.run_at.astimezone(timezone.utc),
            "repeat_every_minutes": payload.repeat_every_minutes,
            "runs_count": 0,
            "created_at": now,
            "updated_at": now,
        }
        with self.engine.begin() as conn:
            row = conn.execute(insert(_schedules).values(**values).returning(_schedules)).one()
        return _to_dict(row)

    def count_active(self, user_id: str) -> int:
        with self.engine.connect() as conn:
            return int(
                conn.execute(
                    select(func.count())
                    .select_from(_schedules)
                    .where(_schedules.c.user_id == user_id, _schedules.c.status == ACTIVE)
                ).scalar_one()
            )

    def list_for_user(self, user_id: str) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(_schedules)
                .where(_schedules.c.user_id == user_id)
                .order_by(_schedules.c.created_at.desc())
            ).all()
        return [_to_dict(r) for r in rows]

    def get_owned(self, schedule_id: str, user_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(_schedules).where(
                    _schedules.c.id == schedule_id, _schedules.c.user_id == user_id
                )
            ).one_or_none()
        return _to_dict(row) if row is not None else None

    def delete_owned(self, schedule_id: str, user_id: str) -> bool:
        with self.engine.begin() as conn:
            result = conn.execute(
                delete(_schedules).where(
                    _schedules.c.id == schedule_id, _schedules.c.user_id == user_id
                )
            )
        return result.rowcount == 1

    def due(self, now: datetime, limit: int = _BATCH) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(_schedules)
                .where(_schedules.c.status == ACTIVE, _schedules.c.next_run_at <= now)
                .order_by(_schedules.c.next_run_at)
                .limit(limit)
            ).all()
        return [_to_dict(r) for r in rows]

    def record_run(
        self,
        schedule: dict[str, Any],
        *,
        now: datetime,
        job_id: str | None,
        error: str | None,
    ) -> bool:
        """Advance run N -> N+1 only if nobody else did (compare-and-set on runs_count)."""
        every = schedule["repeat_every_minutes"]
        values: dict[str, Any] = {
            "runs_count": schedule["runs_count"] + 1,
            "last_run_at": now,
            "last_job_id": job_id if job_id is not None else schedule["last_job_id"],
            "last_error": error,
            "updated_at": now,
        }
        if every:
            values["next_run_at"] = next_slot_after(schedule["next_run_at"], every, now)
        else:
            values["status"] = COMPLETED if error is None else FAILED
        with self.engine.begin() as conn:
            result = conn.execute(
                update(_schedules)
                .where(
                    _schedules.c.id == schedule["id"],
                    _schedules.c.status == ACTIVE,
                    _schedules.c.runs_count == schedule["runs_count"],
                )
                .values(**values)
            )
        return result.rowcount == 1


class YouTubeScheduler:
    """Owns schedule CRUD rules and the background tick that runs due schedules."""

    def __init__(self, youtube: YouTubeService, engine: Engine) -> None:
        self.youtube = youtube
        self.settings = youtube.settings
        self.store = YouTubeScheduleStore(engine)

    # ---- API-facing -----------------------------------------------------------------------

    def create(self, user_id: str, payload: CreateYouTubeScheduleIn) -> dict[str, Any]:
        if not self.settings.youtube_enabled:
            raise ApiError(404, "YouTube video creation is not enabled.", "youtube_disabled")
        if payload.language not in self.settings.languages:
            raise ApiError(
                422,
                f"Language must be one of: {', '.join(self.settings.languages)}.",
                "validation_error",
                {"language": "Unsupported language."},
            )
        limit = self.settings.youtube_max_schedules_per_user
        if self.store.count_active(user_id) >= limit:
            raise ApiError(
                422,
                f"You can have at most {limit} active schedules. Delete one to add another.",
                "schedule_limit_reached",
            )
        # Same content check as an immediate job, so a bad prompt fails now, not at 3 a.m.
        self.youtube.check_prompt(payload.prompt)
        self.youtube.check_mode(payload.mode)
        return self.store.create(user_id, payload)

    def to_out(self, row: dict[str, Any]) -> YouTubeScheduleOut:
        return YouTubeScheduleOut(
            id=row["id"],
            status=row["status"],
            prompt=row["prompt"],
            language=row["language"],
            pipeline=row["pipeline"],
            tier=row["tier"],
            mode=row["mode"],
            target_duration_seconds=row["target_duration_seconds"],
            next_run_at=_iso(row["next_run_at"]) or "",
            repeat_every_minutes=row["repeat_every_minutes"],
            runs_count=row["runs_count"],
            last_run_at=_iso(row["last_run_at"]),
            last_job_id=row["last_job_id"],
            last_error=row["last_error"],
            created_at=_iso(row["created_at"]) or "",
            updated_at=_iso(row["updated_at"]) or "",
        )

    # ---- Background ------------------------------------------------------------------------

    def run_due(self, now: datetime | None = None) -> int:
        """Enqueue every due schedule once. Returns how many runs were recorded."""
        current = now or _now()
        recorded = 0
        for schedule in self.store.due(current):
            run_number = schedule["runs_count"] + 1
            key = f"sched-{schedule['id']}-{run_number}"
            job_id: str | None = None
            error: str | None = None
            try:
                job = self.youtube.enqueue(
                    schedule["user_id"],
                    CreateYouTubeJobIn(
                        prompt=schedule["prompt"],
                        language=schedule["language"],
                        pipeline=schedule["pipeline"],
                        tier=schedule["tier"],
                        mode=schedule["mode"],
                        target_duration_seconds=schedule["target_duration_seconds"],
                    ),
                    idempotency_key=key,
                )
                job_id = job["id"]
            except ApiError as exc:
                # Customer-readable reason (e.g. not enough credits); shown on the schedule.
                error = exc.detail
            except Exception:
                log.exception("youtube schedule %s run %d failed", schedule["id"], run_number)
                error = "This scheduled run could not start."
            if self.store.record_run(schedule, now=current, job_id=job_id, error=error):
                recorded += 1
                log.info(
                    "youtube_schedule_run schedule=%s run=%d job=%s ok=%s",
                    schedule["id"],
                    run_number,
                    job_id,
                    error is None,
                )
        return recorded

    async def run_loop(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.run_due)
            except Exception:
                log.exception("youtube scheduler tick failed")
            await asyncio.sleep(self.settings.youtube_scheduler_interval_seconds)
