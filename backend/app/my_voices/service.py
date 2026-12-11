"""Cloned voices: create (charge 150 in the insert's transaction), clone in the background, recover
after a restart, list, delete (M5.7, T-591; D-079; docs/M5.6-PLAN.md, Release B interface sheet).

Money (backend rules 3, 4, 5, 9): every status change is compare-and-set from `cloning`, and its
ledger step (`clone_return` on a clear failure) commits in the same transaction. A paid clone is
never retried: a restart or an unknown outcome moves the voice to `needs_review` with the charge
kept, for staff (`python -m app.my_voices.staff`). Only `app.wallet.ledger` writes the wallet."""

import asyncio
import logging
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import Connection, Engine, Row, Table, func, insert, select, update
from sqlalchemy.exc import IntegrityError

from ..core.config import Settings
from ..core.errors import ApiError
from ..media.recording import PreparedRecording
from ..providers import (
    CloneLockInFailed,
    CloneOutcomeUnknown,
    Provider,
    ProviderError,
    _clone_accepted_callback,
)
from ..wallet import ledger
from .models import CLONING, FAILED, NEEDS_REVIEW, READY, ClonedVoice

log = logging.getLogger("avatar")

voices: Table = ClonedVoice.__table__  # type: ignore[assignment]

SAMPLE_FILE = "sample.wav"
RECONCILE_EVERY_SECONDS = 30.0

CLEAR_FAILURE = (
    "We could not make a voice from this recording. The {price} credits were returned. "
    "Please record again in a quiet room, speaking clearly."
)
UNKNOWN_OUTCOME = (
    "Something went wrong while making this voice. We are checking it, and if no voice was made "
    "the {price} credits will be returned. Contact support if this does not change within a day."
)
INTERRUPTED = (
    "Making this voice was interrupted by a server restart. It was not tried again, to avoid a "
    "double charge. We are checking it; contact support if this does not change within a day."
)
VOICE_BUSY = "This voice is still being made. You can delete it when it is ready or has failed."


def _now() -> datetime:
    return datetime.now(timezone.utc)


def to_dict(row: Row) -> dict:
    return dict(row._mapping)


def _active(user_id: str):
    """Voices that count against the cap: not deleted, not failed."""
    return (
        (voices.c.user_id == user_id) & voices.c.deleted_at.is_(None) & (voices.c.status != FAILED)
    )


def count_active(conn: Connection, user_id: str) -> int:
    return conn.execute(
        select(func.count()).select_from(voices).where(_active(user_id))
    ).scalar_one()


def get_any_owned(engine: Engine, user_id: str, voice_id: str) -> dict | None:
    """The user's voice, deleted or not; None for an unknown id or another user's."""
    with engine.connect() as conn:
        row = conn.execute(
            select(voices).where(voices.c.id == voice_id, voices.c.user_id == user_id)
        ).first()
    return to_dict(row) if row else None


def voice_name(engine: Engine, voice_id: str) -> str | None:
    """A voice's name, deleted or not (shown on jobs that used it)."""
    with engine.connect() as conn:
        return conn.execute(select(voices.c.name).where(voices.c.id == voice_id)).scalar()


def finish(
    engine: Engine,
    voice_id: str,
    status: str,
    *,
    from_status: str = CLONING,
    refund: bool = False,
    **values: object,
) -> bool:
    """Compare-and-set `from_status` -> `status`, with `clone_return` in the same transaction when
    `refund`. Returns False (and changes nothing) if the voice was not in `from_status`."""
    with engine.begin() as conn:
        row = conn.execute(
            update(voices)
            .where(voices.c.id == voice_id, voices.c.status == from_status)
            .values(status=status, updated_at=_now(), **values)
            .returning(voices.c.user_id)
        ).first()
        if row is None:
            return False
        if refund:
            ledger.clone_return(conn, row.user_id, voice_id)
    return True


class MyVoiceService:
    def __init__(self, settings: Settings, engine: Engine, provider: Provider):
        self.settings = settings
        self.engine = engine
        self.provider = provider
        self._tasks: set[asyncio.Task] = set()

    def voice_dir(self, voice_id: str) -> Path:
        return self.settings.cloned_voices_dir / voice_id

    # ---- reads -----------------------------------------------------------------------------

    def list_owned(self, user_id: str) -> tuple[list[dict], int]:
        """The user's voices that are not deleted, newest first, and how many count to the cap."""
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(voices)
                .where(voices.c.user_id == user_id, voices.c.deleted_at.is_(None))
                .order_by(voices.c.created_at.desc(), voices.c.id.desc())
            ).all()
            used = count_active(conn, user_id)
        return [to_dict(r) for r in rows], used

    def get_owned(self, user_id: str, voice_id: str) -> dict:
        """The user's voice; 404 `voice_not_found` if unknown, another user's, or deleted."""
        voice = get_any_owned(self.engine, user_id, voice_id)
        if voice is None or voice["deleted_at"] is not None:
            raise ApiError(404, "We could not find that voice.", "voice_not_found")
        return voice

    def get_by_idempotency_key(self, user_id: str, idempotency_key: str) -> dict | None:
        """Existing non-failed voice for `(user_id, idempotency_key)`, or None."""
        with self.engine.connect() as conn:
            row = conn.execute(
                select(voices).where(
                    voices.c.user_id == user_id,
                    voices.c.idempotency_key == idempotency_key,
                )
            ).first()
        return to_dict(row) if row else None

    def check_cap(self, user_id: str) -> None:
        with self.engine.connect() as conn:
            used = count_active(conn, user_id)
        if used >= self.settings.max_cloned_voices:
            raise self._limit_error()

    def _limit_error(self) -> ApiError:
        message = (
            f"You already have {self.settings.max_cloned_voices} voices. "
            "Delete one to make a new voice."
        )
        return ApiError(422, message, "voice_limit_reached")

    # ---- create ----------------------------------------------------------------------------

    def create(
        self,
        user_id: str,
        name: str,
        recording: PreparedRecording,
        consent_version: str,
        *,
        idempotency_key: str | None = None,
    ) -> dict:
        """Insert the voice at `cloning` and charge `clone_price_credits` in ONE transaction, then
        start the clone in the background. The charge locks the user's wallet row first, so the
        cap is counted again under that lock and two requests at once cannot pass it. If
        `idempotency_key` is set and already exists for this user, return the existing row without
        charging or cloning again (concurrent races roll back via the partial unique index)."""
        if idempotency_key is not None:
            existing = self.get_by_idempotency_key(user_id, idempotency_key)
            if existing is not None:
                return existing
        voice_id = uuid.uuid4().hex
        folder = self.voice_dir(voice_id)
        price = self.settings.clone_price_credits
        now = _now()
        folder.mkdir(parents=True)
        try:
            (folder / SAMPLE_FILE).write_bytes(recording.data)
            with self.engine.begin() as conn:
                ledger.clone_charge(conn, user_id, voice_id, price)
                if count_active(conn, user_id) >= self.settings.max_cloned_voices:
                    raise self._limit_error()
                row = conn.execute(
                    insert(voices)
                    .values(
                        id=voice_id,
                        user_id=user_id,
                        name=name,
                        status=CLONING,
                        idempotency_key=idempotency_key,
                        languages=",".join(self.settings.clone_languages),
                        sample_seconds=recording.duration_seconds,
                        consent_version=consent_version,
                        consent_at=now,
                        created_at=now,
                        updated_at=now,
                    )
                    .returning(*voices.c)
                ).one()
        except IntegrityError:
            shutil.rmtree(folder, ignore_errors=True)
            if idempotency_key is not None:
                existing = self.get_by_idempotency_key(user_id, idempotency_key)
                if existing is not None:
                    return existing
            raise
        except BaseException as exc:
            shutil.rmtree(folder, ignore_errors=True)
            if isinstance(exc, ledger.InsufficientCredits):
                raise ApiError(
                    402,
                    f"Making a voice costs {price} credits. You have {exc.available}.",
                    "insufficient_credits",
                ) from None
            raise
        task = asyncio.create_task(self._clone(voice_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return to_dict(row)

    async def _clone(self, voice_id: str) -> None:
        """The paid clone. Never retried. Every path leaves the voice out of `cloning`, except a
        database failure, which leaves it for the startup recovery (-> needs_review)."""
        price = self.settings.clone_price_credits
        folder = self.voice_dir(voice_id)
        sample = folder / SAMPLE_FILE
        # The lock-in is spoken in the first clone language; the voice serves all of them.
        language = self.settings.clone_languages[0]
        unknown = UNKNOWN_OUTCOME.format(price=price)
        token = _clone_accepted_callback.set(
            lambda request_id: self._record_request_id(voice_id, request_id)
        )
        try:
            try:
                cloned = await self.provider.clone_voice(
                    sample, self.settings.clone_lock_in_text[language], language
                )
            except ProviderError:
                # A clear refusal: nothing was cloned, so the charge is returned (D-079).
                # Clear idempotency_key so a refunded failure can be retried with the same key.
                log.exception("cloning voice %s failed", voice_id)
                self._finish_logged(
                    voice_id,
                    FAILED,
                    refund=True,
                    idempotency_key=None,
                    failure_reason=CLEAR_FAILURE.format(price=price),
                )
                return
            except CloneLockInFailed as exc:
                log.exception("voice %s was cloned but its lock-in failed", voice_id)
                self._finish_logged(
                    voice_id,
                    NEEDS_REVIEW,
                    provider_voice_id=exc.provider_voice_id,
                    failure_reason=unknown,
                )
                return
            except CloneOutcomeUnknown as exc:
                log.exception("cloning voice %s ended with an unknown outcome", voice_id)
                extra: dict[str, object] = {"failure_reason": unknown}
                if exc.request_id:
                    extra["provider_request_id"] = exc.request_id
                self._finish_logged(voice_id, NEEDS_REVIEW, **extra)
                return
            except Exception:
                # Unknown outcome: the provider may have made (and billed) the clone. For staff.
                log.exception("cloning voice %s ended with an unknown outcome", voice_id)
                self._finish_logged(voice_id, NEEDS_REVIEW, failure_reason=unknown)
                return
            try:
                preview_file = f"preview.{cloned.preview.extension}"
                (folder / preview_file).write_bytes(cloned.preview.data)
            except Exception:
                # The paid clone succeeded; keep its id so reconciliation or staff can finish it.
                log.exception("could not store the preview of voice %s", voice_id)
                self._finish_logged(
                    voice_id,
                    NEEDS_REVIEW,
                    provider_voice_id=cloned.provider_voice_id,
                    failure_reason=unknown,
                )
                return
            self._finish_logged(
                voice_id,
                READY,
                provider_voice_id=cloned.provider_voice_id,
                preview_file=preview_file,
            )
        finally:
            _clone_accepted_callback.reset(token)
            # The raw sample is not needed after the attempt; only the preview is kept.
            sample.unlink(missing_ok=True)

    def _record_request_id(self, voice_id: str, request_id: str) -> None:
        """Persist the provider request id as soon as the provider accepts the clone."""
        try:
            with self.engine.begin() as conn:
                conn.execute(
                    update(voices)
                    .where(voices.c.id == voice_id, voices.c.provider_request_id.is_(None))
                    .values(provider_request_id=request_id, updated_at=_now())
                )
        except Exception:
            log.exception("could not persist provider_request_id for voice %s", voice_id)

    def _record_provider_voice_id(self, voice_id: str, provider_voice_id: str) -> None:
        """Persist provider_voice_id on a needs_review voice without leaving needs_review."""
        with self.engine.begin() as conn:
            conn.execute(
                update(voices)
                .where(voices.c.id == voice_id, voices.c.status == NEEDS_REVIEW)
                .values(provider_voice_id=provider_voice_id, updated_at=_now())
            )

    def _finish_logged(self, voice_id: str, status: str, **kwargs: object) -> None:
        try:
            if not finish(self.engine, voice_id, status, **kwargs):  # type: ignore[arg-type]
                log.warning("voice %s was no longer cloning; %s not recorded", voice_id, status)
        except Exception:
            log.exception("could not record the outcome of voice %s", voice_id)

    async def wait_for_clones(self, timeout: float) -> None:
        """At shutdown: wait up to `timeout` seconds for running clones to record their outcome,
        then cancel the rest. A cancelled clone stays `cloning` and the next startup moves it to
        needs_review (recover_interrupted); it is never cloned again."""
        pending = set(self._tasks)
        if not pending:
            return
        _, still_running = await asyncio.wait(pending, timeout=timeout)
        if still_running:
            log.warning(
                "%d voice clone(s) still running at shutdown were cancelled", len(still_running)
            )
            for task in still_running:
                task.cancel()
            await asyncio.gather(*still_running, return_exceptions=True)

    # ---- restart recovery ------------------------------------------------------------------

    def recover_interrupted(self) -> int:
        """Run once at startup. A voice still at `cloning` was cut off mid-call: its outcome is
        unknown, so it moves to `needs_review` with the charge kept; it is never cloned again
        (no duplicate paid call). Returns how many were moved."""
        with self.engine.begin() as conn:
            result = conn.execute(
                update(voices)
                .where(voices.c.status == CLONING)
                .values(status=NEEDS_REVIEW, failure_reason=INTERRUPTED, updated_at=_now())
            )
        if result.rowcount:
            log.warning(
                "%d voice(s) interrupted while cloning moved to needs_review", result.rowcount
            )
        return result.rowcount

    # ---- needs_review reconciliation -------------------------------------------------------

    async def reconcile_once(self) -> int:
        """Reconcile `needs_review` voices without ever re-submitting `clone_voice()`. Polling a
        queued clone repeats every run; the paid preview speech call is made at most
        `clone_preview_recovery_max_attempts` times per voice.
        Returns the number of voices transitioned to `ready` or `failed`."""
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(voices)
                .where(voices.c.status == NEEDS_REVIEW, voices.c.deleted_at.is_(None))
                .order_by(voices.c.created_at)
            ).all()
        resolved = 0
        for row in rows:
            voice = to_dict(row)
            if await self._reconcile_one(voice):
                resolved += 1
        return resolved

    async def _reconcile_one(self, voice: dict) -> bool:
        voice_id = voice["id"]
        provider_voice_id = voice.get("provider_voice_id")
        provider_request_id = voice.get("provider_request_id")
        price = self.settings.clone_price_credits

        if not provider_voice_id:
            if not provider_request_id:
                return False
            try:
                poll = await self.provider.poll_clone(provider_request_id)
            except Exception:
                log.exception("reconciling clone %s failed while polling", voice_id)
                return False
            if poll.state == "failed":
                return finish(
                    self.engine,
                    voice_id,
                    FAILED,
                    from_status=NEEDS_REVIEW,
                    refund=True,
                    idempotency_key=None,
                    failure_reason=CLEAR_FAILURE.format(price=price),
                )
            if poll.state != "done" or not poll.provider_voice_id:
                return False
            provider_voice_id = poll.provider_voice_id
            self._record_provider_voice_id(voice_id, provider_voice_id)

        return await self._recover_preview_and_mark_ready(voice_id, provider_voice_id)

    def _claim_preview_attempt(self, voice_id: str) -> int | None:
        """Count one paid preview try before it is made (compare-and-set on `needs_review` and the
        cap). Returns the try's number, or None when the voice is no longer in `needs_review` or
        its tries are used up; the voice then waits for staff (`python -m app.my_voices.staff`)."""
        limit = self.settings.clone_preview_recovery_max_attempts
        with self.engine.begin() as conn:
            row = conn.execute(
                update(voices)
                .where(
                    voices.c.id == voice_id,
                    voices.c.status == NEEDS_REVIEW,
                    voices.c.deleted_at.is_(None),
                    voices.c.preview_recovery_attempts < limit,
                )
                .values(
                    preview_recovery_attempts=voices.c.preview_recovery_attempts + 1,
                    updated_at=_now(),
                )
                .returning(voices.c.preview_recovery_attempts)
            ).first()
        return None if row is None else row.preview_recovery_attempts

    async def _recover_preview_and_mark_ready(self, voice_id: str, provider_voice_id: str) -> bool:
        language = self.settings.clone_languages[0]
        attempt = self._claim_preview_attempt(voice_id)
        if attempt is None:
            return False
        try:
            preview = await self.provider.synthesize_speech(
                self.settings.clone_lock_in_text[language],
                language,
                custom_voice_id=provider_voice_id,
            )
            folder = self.voice_dir(voice_id)
            folder.mkdir(parents=True, exist_ok=True)
            preview_file = f"preview.{preview.extension}"
            (folder / preview_file).write_bytes(preview.data)
        except Exception:
            log.exception("recovering preview for voice %s failed (try %d)", voice_id, attempt)
            if attempt >= self.settings.clone_preview_recovery_max_attempts:
                log.warning(
                    "voice %s: preview recovery stopped after %d tries; it waits for staff",
                    voice_id,
                    attempt,
                )
            return False
        return finish(
            self.engine,
            voice_id,
            READY,
            from_status=NEEDS_REVIEW,
            provider_voice_id=provider_voice_id,
            preview_file=preview_file,
            failure_reason=None,
        )

    async def run_reconciler(self) -> None:
        while True:
            await asyncio.sleep(RECONCILE_EVERY_SECONDS)
            try:
                await self.reconcile_once()
            except Exception:
                log.exception("voice clone reconciliation run failed")

    # ---- delete ----------------------------------------------------------------------------

    def delete(self, user_id: str, voice_id: str) -> None:
        """Soft delete: sets `deleted_at` and removes our files. The provider's copy stays
        (Q-23, D-079). No money moves. A voice still `cloning` cannot be deleted (409): its paid
        clone is running and needs the voice's row and sample folder (T-596)."""
        with self.engine.begin() as conn:
            row = conn.execute(
                update(voices)
                .where(
                    voices.c.id == voice_id,
                    voices.c.user_id == user_id,
                    voices.c.deleted_at.is_(None),
                    voices.c.status != CLONING,
                )
                .values(deleted_at=_now(), updated_at=_now())
                .returning(voices.c.id)
            ).first()
        if row is None:
            existing = get_any_owned(self.engine, user_id, voice_id)
            if existing is not None and existing["deleted_at"] is None:
                raise ApiError(409, VOICE_BUSY, "voice_busy")
            raise ApiError(404, "We could not find that voice.", "voice_not_found")
        shutil.rmtree(self.voice_dir(voice_id), ignore_errors=True)
