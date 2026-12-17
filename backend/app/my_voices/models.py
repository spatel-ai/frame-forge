"""SQLAlchemy model for the cloned voices table (migration 0016, T-591; D-079).

Only `app.my_voices.service` (and its staff command) writes this table. A voice belongs to one user
and is never shown to another (R-12). Deleting is soft (`deleted_at`): the row stays for the
ledger reference and for jobs that used the voice."""

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Double, ForeignKey, Index, Integer, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from ..auth import models as _auth_models  # noqa: F401  (registers `users` for the foreign key)
from ..core.database import Base

CLONING = "cloning"
READY = "ready"
FAILED = "failed"
NEEDS_REVIEW = "needs_review"
STATUSES = (CLONING, READY, FAILED, NEEDS_REVIEW)


class ClonedVoice(Base):
    __tablename__ = "cloned_voices"
    __table_args__ = (
        CheckConstraint(
            "status IN (" + ", ".join(f"'{s}'" for s in STATUSES) + ")",
            name="ck_cloned_voices_status",
        ),
        CheckConstraint("char_length(name) BETWEEN 1 AND 40", name="ck_cloned_voices_name_length"),
        Index("ix_cloned_voices_user_id", "user_id"),
        Index("ix_cloned_voices_status", "status"),
        Index(
            "ix_cloned_voices_user_idempotency_key",
            "user_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(Text, ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    # The provider's id for the clone; set once it is ready (or by staff, `mark-ready`).
    provider_voice_id: Mapped[str | None] = mapped_column(Text)
    # Provider request/job reference persisted as soon as the clone is accepted.
    provider_request_id: Mapped[str | None] = mapped_column(Text)
    # Optional client Idempotency-Key (scoped per user while not failed).
    idempotency_key: Mapped[str | None] = mapped_column(Text)
    # Comma list, from `clone_languages` when the voice was made.
    languages: Mapped[str] = mapped_column(Text)
    sample_seconds: Mapped[float] = mapped_column(Double)
    # File name inside the voice's folder: the lock-in clip played as the preview.
    preview_file: Mapped[str | None] = mapped_column(Text)
    failure_reason: Mapped[str | None] = mapped_column(Text)
    # Paid preview speech calls the reconciler has started for this voice (migration 0019);
    # capped by `clone_preview_recovery_max_attempts`.
    preview_recovery_attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    consent_version: Mapped[str] = mapped_column(Text)
    consent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
