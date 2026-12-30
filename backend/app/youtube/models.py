"""SQLAlchemy ORM model for `youtube_jobs` (PostgreSQL queue + credit tracking)."""

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    false,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from ..auth import models as _auth_models  # noqa: F401
from ..core.database import Base


class YouTubeJob(Base):
    __tablename__ = "youtube_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued','planning','assets_ready','rendering','uploading',"
            "'parts','assembling','paused','completed','failed','cancelled')",
            name="ck_youtube_jobs_status",
        ),
        CheckConstraint("tier IN ('standard','premium')", name="ck_youtube_jobs_tier"),
        CheckConstraint("mode IN ('standard','studio','cinematic')", name="ck_youtube_jobs_mode"),
        CheckConstraint(
            "pipeline IN ('animated-explainer','documentary-montage','cinematic')",
            name="ck_youtube_jobs_pipeline",
        ),
        # An edit is free (D-106) and a part holds nothing (its long video does, D-108): only
        # those may hold 0 credits.
        CheckConstraint(
            "credits_held > 0 OR "
            "((edited_from_id IS NOT NULL OR parent_id IS NOT NULL) AND credits_held = 0)",
            name="ck_youtube_jobs_credits_held",
        ),
        Index("ix_youtube_jobs_status_created", "status", "created_at"),
        Index("ix_youtube_jobs_user_created", "user_id", "created_at"),
        Index("ix_youtube_jobs_edited_from", "edited_from_id"),
        Index("ix_youtube_jobs_parent", "parent_id"),
        Index(
            "ix_youtube_jobs_user_idempotency_key",
            "user_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(Text, ForeignKey("users.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(Text, server_default="queued")
    tier: Mapped[str] = mapped_column(Text, server_default="standard")
    pipeline: Mapped[str] = mapped_column(Text, server_default="animated-explainer")
    mode: Mapped[str] = mapped_column(Text, server_default="standard")
    language: Mapped[str] = mapped_column(Text)
    prompt: Mapped[str] = mapped_column(Text)
    target_duration_seconds: Mapped[int] = mapped_column(Integer, server_default="30")
    worker_id: Mapped[str | None] = mapped_column(Text)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    render_attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    credits_held: Mapped[int] = mapped_column(Integer)
    credits_captured: Mapped[bool] = mapped_column(Boolean, server_default=false())
    estimated_cost_usd: Mapped[Decimal] = mapped_column(Numeric(10, 4), server_default="0")
    actual_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    needs_review: Mapped[bool] = mapped_column(Boolean, server_default=false())
    plan_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # The worker's short, fixed step messages for the customer, newest last (D-101).
    progress: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)
    # Hidden from the main list, never deleted (D-105).
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Scene-by-scene edits (D-106): the video this one edits, the customer's edit list, and when
    # this video's recipe (the sources an edit starts from) is deleted.
    edited_from_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("youtube_jobs.id", ondelete="SET NULL")
    )
    # D-106: {"scenes": [...], "video_instruction": ...}; edits queued before 2026-12-24 hold
    # only the scene list.
    edit_request: Mapped[dict[str, Any] | list[dict[str, Any]] | None] = mapped_column(JSON)
    recipe_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Long videos made in parts (D-108). A part has `parent_id` (its long video) and
    # `part_index` (1-based) and `part_plan` (its scenes, narration and continuity note); the long
    # video has `part_count` once it is planned.
    parent_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("youtube_jobs.id", ondelete="CASCADE")
    )
    part_index: Mapped[int | None] = mapped_column(Integer)
    part_count: Mapped[int | None] = mapped_column(Integer)
    part_plan: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    output_file: Mapped[str | None] = mapped_column(Text)
    output_key: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    idempotency_key: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class YouTubeSchedule(Base):
    """A prompt that the backend scheduler turns into a YouTube job at `next_run_at` (D-089).

    One-shot when `repeat_every_minutes` is NULL; otherwise it repeats. `runs_count` numbers the
    runs: run N enqueues with idempotency key `sched-<id>-<N>`, so a crash or a second backend
    instance can never create two jobs (two credit holds) for the same run.
    """

    __tablename__ = "youtube_schedules"
    __table_args__ = (
        CheckConstraint(
            "status IN ('active','completed','failed')", name="ck_youtube_schedules_status"
        ),
        CheckConstraint("tier IN ('standard','premium')", name="ck_youtube_schedules_tier"),
        CheckConstraint(
            "mode IN ('standard','studio','cinematic')", name="ck_youtube_schedules_mode"
        ),
        CheckConstraint(
            "pipeline IN ('animated-explainer','documentary-montage','cinematic')",
            name="ck_youtube_schedules_pipeline",
        ),
        CheckConstraint(
            "repeat_every_minutes IS NULL OR repeat_every_minutes >= 15",
            name="ck_youtube_schedules_repeat",
        ),
        Index("ix_youtube_schedules_due", "status", "next_run_at"),
        Index("ix_youtube_schedules_user_created", "user_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(Text, ForeignKey("users.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(Text, server_default="active")
    prompt: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(Text)
    pipeline: Mapped[str] = mapped_column(Text)
    tier: Mapped[str] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(Text, server_default="standard")
    target_duration_seconds: Mapped[int] = mapped_column(Integer)
    next_run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    repeat_every_minutes: Mapped[int | None] = mapped_column(Integer)
    runs_count: Mapped[int] = mapped_column(Integer, server_default="0")
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_job_id: Mapped[str | None] = mapped_column(Text)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
