"""Job and config routes, mounted under /api/v1."""

import logging
from datetime import datetime, timezone
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, RedirectResponse

from ..account import service as account_service
from ..account.text import clean_card_text
from ..auth.deps import CurrentUser, current_user
from ..banners import service as banner_library
from ..core.config import Settings
from ..core.errors import ApiError, ErrorOut
from ..media.recording import (
    PreparedRecording,
    RecordingError,
    RecordingToolMissing,
    prepare_recording,
)
from ..my_voices import service as my_voices
from ..my_voices.models import READY as VOICE_READY
from ..my_voices.schemas import CloneOptionsOut
from ..scripts import service as script_library
from ..voice_presets.schemas import SpokenVoiceOut, VoiceOptionsOut, VoicePresetOut
from ..wallet import ledger
from . import db
from .schemas import (
    ApproveIn,
    ConfigOut,
    FailureKind,
    JobOut,
    JobsOut,
    JobSummaryOut,
    SavedVoicesOut,
)
from .service import JobService

SPEAKER_NAME_MAX = 60

router = APIRouter(prefix="/api/v1")
log = logging.getLogger("avatar")

_INVALID: dict[int | str, dict[str, Any]] = {422: {"model": ErrorOut}}
_UNAUTHENTICATED: dict[int | str, dict[str, Any]] = {401: {"model": ErrorOut}}
_NOT_FOUND: dict[int | str, dict[str, Any]] = {
    **_UNAUTHENTICATED,
    404: {"model": ErrorOut},
    **_INVALID,
}
_UNCONFIRMED: dict[int | str, dict[str, Any]] = {403: {"model": ErrorOut}}
# 402 insufficient_credits: fewer credits available than the voice price (create) or the video
# price (approve). D-006, D-038; the detail states the amounts.
_CREDITS: dict[int | str, dict[str, Any]] = {402: {"model": ErrorOut}}

User = Annotated[CurrentUser, Depends(current_user)]


def _confirmed_user(user: User) -> CurrentUser:
    _require_confirmed_email(user)
    return user


ConfirmedUser = Annotated[CurrentUser, Depends(_confirmed_user)]


def _service(request: Request) -> JobService:
    return request.app.state.service


def _paying_user(request: Request, user: ConfirmedUser) -> CurrentUser:
    # 402 after 401 and 403, ahead of input validation (the voice charge itself happens in the
    # job's creation transaction; this read-only check only orders the errors).
    _service(request).check_can_afford_voice(user.id)
    return user


PayingUser = Annotated[CurrentUser, Depends(_paying_user)]


# The Videos page filter (T-501): None means every status.
_STATUS_FILTERS: dict[str, tuple[str, ...] | None] = {
    "all": None,
    "ready": (db.COMPLETED,),
    "in_progress": db.IN_PROGRESS,
    "failed": (db.FAILED,),
}


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _failure_kind(job: dict) -> FailureKind | None:
    """Which failure screen applies, from what the job stored (HLD §5.2). A voice that never
    reached the customer has no audio file; a too-long voice has one but was never approved."""
    if job["status"] != "failed":
        return None
    if not job["audio_file"]:
        return "voice_unknown" if job["needs_review"] else "voice_failed"
    if not job["approve_attempt"]:
        return "voice_too_long"
    return "video_unknown" if job["needs_review"] else "video_failed"


def _voice_reusable(settings: Settings, job: dict) -> bool:
    # D-043: a failed job's voice, if it exists and fits the current length limit (D-056).
    seconds = job["audio_duration_seconds"]
    return (
        job["status"] == "failed"
        and bool(job["audio_file"])
        and seconds is not None
        and seconds <= settings.max_audio_seconds
    )


def _video_expired(job: dict) -> bool:
    """D-065 (R-24): the job's video is stored in S3 or is the provider's link, and its 30 days
    have passed. A local file (mock mode) never expires."""
    if job["video_file"] or not (job["video_key"] or job["video_url"]):
        return False
    if not job["video_expires_at"]:
        return False
    return datetime.fromisoformat(job["video_expires_at"]) <= datetime.now(timezone.utc)


def _voice_name(request: Request, job: dict) -> str | None:
    """The chosen voice's name (M5.7): the preset's, or the cloned voice's even if deleted later."""
    if job.get("voice_kind") == "preset" and job.get("voice_preset_id"):
        preset = _settings(request).preset_by_id(job["voice_preset_id"])
        return preset.name if preset else None
    if job.get("voice_kind") == "my_voice" and job.get("my_voice_id"):
        return my_voices.voice_name(_service(request).store.engine, job["my_voice_id"])
    return None


def _public(request: Request, job: dict) -> JobOut:
    voice_credits, video_credits = ledger.job_charge_parts(
        _service(request).store.engine, job["id"]
    )
    return JobOut(
        id=job["id"],
        status=job["status"],
        language=job["language"],
        script=job["script"],
        audio_duration_seconds=job["audio_duration_seconds"],
        # T-303: fixed when the voice was ready (D-006). T-304: what the ledger actually took.
        price_credits=job["price_credits"],
        charged_credits=voice_credits + video_credits,
        voice_credits=voice_credits,
        video_credits=video_credits,
        audio_url=f"/api/v1/jobs/{job['id']}/audio" if job["audio_file"] else None,
        image_url=f"/api/v1/jobs/{job['id']}/image",
        video_url=(
            f"/api/v1/jobs/{job['id']}/video"
            if job["video_file"] or job["video_key"] or job["video_url"]
            else None
        ),
        video_expired=_video_expired(job),
        error=job["error"],
        failure_kind=_failure_kind(job),
        voice_reusable=_voice_reusable(_settings(request), job),
        needs_review=bool(job["needs_review"]),
        # The M5 columns arrive with T-509 and T-516; until then none is recorded.
        consent_at=job["consent_at"],
        script_id=job["script_id"],
        voice_from_job_id=None,
        start_template=None,
        end_template=None,
        banners_applied=job["banners_applied"],  # D-019, D-066
        # M5.6 columns arrive with T-572; absent until then.
        voice_kind=job.get("voice_kind"),
        voice_preset_id=job.get("voice_preset_id"),
        my_voice_id=job.get("my_voice_id"),
        voice_name=_voice_name(request, job),
        speaker_name=job.get("speaker_name"),
        image_reframed=bool(job.get("image_reframed")),
        created_at=job["created_at"],
        updated_at=job["updated_at"],
    )


def _require_confirmed_email(user: CurrentUser) -> None:
    if not user.email_verified:
        raise ApiError(
            403,
            "Confirm your email to make videos. We sent you a link; you can ask for a new one.",
            "email_not_verified",
        )


def _load(request: Request, user: CurrentUser, job_id: str) -> dict:
    # Missing, someone else's and ownerless jobs all look the same: 404 (R-12).
    job = _service(request).store.get_owned(job_id, user.id)
    if job is None:
        raise ApiError(404, "Job not found.", "job_not_found")
    return job


def _voice_options(settings: Settings) -> VoiceOptionsOut:
    """M5.6 (R-89, R-91): the preset voices and the spoken-voice rules. A preset's
    `sample_languages` are the languages whose clip exists on disk (T-579 makes the clips)."""
    return VoiceOptionsOut(
        presets=[
            VoicePresetOut(
                id=p.id,
                name=p.name,
                gender=p.gender,  # type: ignore[arg-type]  # Settings checks the value
                style=p.style,
                languages=list(settings.languages),
                sample_languages=[
                    lang
                    for lang in settings.languages
                    if (settings.voice_samples_dir / p.id / f"{lang}.wav").is_file()
                ],
            )
            for p in settings.voice_presets
        ],
        sample_texts=dict(settings.voice_sample_texts),
        spoken=SpokenVoiceOut(
            languages=list(settings.spoken_languages),
            consent_text=settings.voice_consent_text,
            consent_version=settings.voice_consent_version,
            max_seconds=settings.max_audio_seconds,
        ),
        clone=(
            CloneOptionsOut(
                languages=list(settings.clone_languages),
                price_credits=settings.clone_price_credits,
                max_voices=settings.max_cloned_voices,
                min_seconds=settings.min_clone_seconds,
                max_seconds=settings.max_clone_seconds,
                sample_texts=dict(settings.clone_sample_texts),
                consent_text=settings.clone_consent_text,
                consent_version=settings.clone_consent_version,
            )
            if settings.cloning_enabled
            else None
        ),
    )


@router.get("/config", response_model=ConfigOut)
def get_config(request: Request) -> ConfigOut:
    settings = _settings(request)
    return ConfigOut(
        # Provider.name is a plain str; ConfigOut narrows it to "mock" | "fal" (providers.py
        # is a money-critical file and is not changed here).
        provider=_service(request).provider.name,  # type: ignore[arg-type]
        max_audio_seconds=settings.max_audio_seconds,
        max_script_chars=settings.max_script_chars,
        max_image_mb=settings.max_image_mb,
        languages=list(settings.languages),
        credits_per_second=settings.credits_per_second,
        voice_price_credits=settings.voice_price_credits,
        payments=settings.payments,  # type: ignore[arg-type]  # Settings checks the value
        razorpay_key_id=settings.razorpay_key_id if settings.payments == "razorpay" else None,
        min_purchase_credits=settings.min_purchase_credits,
        max_purchase_credits=settings.max_purchase_credits,
        payment_fee_bps=settings.payment_fee_bps,
        payment_fee_gst_bps=settings.payment_fee_gst_bps,
        support_email=settings.support_email or None,
        consent_version=settings.consent_version,
        consent_text=settings.consent_text,
        daily_video_limit=settings.effective_daily_video_limit,
        banners_enabled=settings.banners_enabled,
        voice_options=_voice_options(settings),
    )


def _voice_error(status: int, code: str, field: str, message: str) -> ApiError:
    return ApiError(status, message, code, {field: message})


async def _check_voice_choice(
    settings: Settings,
    language: str,
    *,
    voice_kind: str | None,
    voice_preset_id: str | None,
    voice_recording: UploadFile | None,
    voice_consent: bool | None,
    voice_consent_version: str | None,
    voice_from_job_id: str | None,
    my_voice_id: str | None = None,
) -> PreparedRecording | None:
    """The M5.6 voice rules for `POST /jobs` (docs/M5.6-PLAN.md). Returns the prepared recording
    for a spoken script, or None for the default voice, a preset or a cloned voice (the caller
    reads the id; a cloned voice is checked by `_check_my_voice`).
    Everything that can refuse does so here, before anything is charged or written."""
    if voice_kind is None:
        if any(
            v is not None
            for v in (
                voice_preset_id,
                voice_recording,
                voice_consent,
                voice_consent_version,
                my_voice_id,
            )
        ):
            raise _voice_error(422, "validation_error", "voice_kind", "Choose a voice kind.")
        return None
    if voice_from_job_id is not None or voice_kind not in ("preset", "spoken", "my_voice"):
        raise _voice_error(
            422, "validation_error", "voice_kind", "Choose one way to pick the voice."
        )
    if voice_kind == "my_voice":
        return None  # M5.7: `_check_my_voice` checks the voice itself
    if my_voice_id is not None:
        raise _voice_error(
            422, "validation_error", "my_voice_id", "A saved voice goes with My voices only."
        )
    if voice_kind == "preset":
        if voice_preset_id is None or settings.preset_by_id(voice_preset_id) is None:
            raise _voice_error(
                422, "voice_not_available", "voice_preset_id", "Choose one of the ready voices."
            )
        return None  # a ready voice: the job is created as usual, with the preset passed along
    # spoken (R-91, R-92; D-072, D-073)
    if language not in settings.spoken_languages:
        raise _voice_error(
            422,
            "voice_not_available",
            "voice_kind",
            "Recording your own voice is not available in this language yet.",
        )
    if voice_consent is not True:
        raise _voice_error(
            422,
            "voice_consent_required",
            "voice_consent",
            "Confirm this is your own voice and you agree to it being sent to our video provider.",
        )
    if voice_consent_version != settings.voice_consent_version:
        raise _voice_error(
            422,
            "voice_consent_outdated",
            "voice_consent",
            "The voice consent wording has changed. Reload the page and try again.",
        )
    if voice_recording is None:
        raise _voice_error(
            422, "validation_error", "voice_recording", "Record yourself reading the script."
        )
    max_bytes = settings.max_recording_mb * 1024 * 1024
    data = await voice_recording.read(max_bytes + 1)  # never buffer more than the limit
    try:
        return await prepare_recording(
            data,
            min_seconds=settings.min_recording_seconds,
            max_seconds=settings.max_audio_seconds,
            max_bytes=max_bytes,
        )
    except RecordingError as exc:
        raise _voice_error(422, exc.code, "voice_recording", exc.message) from None
    except RecordingToolMissing:
        log.error("voice recording refused: ffprobe or ffmpeg is not installed on the server")
        raise ApiError(
            503,
            "Recording your own voice is not available right now. Please try again later.",
            "recording_unavailable",
        ) from None


def _check_my_voice(
    request: Request, user: CurrentUser, language: str, my_voice_id: str | None
) -> tuple[str, str]:
    """M5.7 (D-079): the cloned voice for `POST /jobs` with `voice_kind=my_voice`. Returns
    (voice id, provider voice id). An unknown or another user's id is 404 `voice_not_found`
    (R-12); the caller's own voice that is not ready, deleted, or not made for the job's language
    is 422 `voice_not_available`, as is any voice while cloning is turned off."""
    settings = _settings(request)
    if my_voice_id is None:
        raise _voice_error(422, "validation_error", "my_voice_id", "Choose one of your voices.")
    voice = my_voices.get_any_owned(_service(request).store.engine, user.id, my_voice_id)
    if voice is None:
        raise ApiError(404, "We could not find that voice.", "voice_not_found")
    if (
        not settings.cloning_enabled
        or voice["deleted_at"] is not None
        or voice["status"] != VOICE_READY
        or not voice["provider_voice_id"]
    ):
        raise _voice_error(
            422, "voice_not_available", "my_voice_id", "This voice is not ready to use."
        )
    if language not in voice["languages"].split(","):
        raise _voice_error(
            422,
            "voice_not_available",
            "my_voice_id",
            f"Your voice cannot speak {language} yet. Choose another voice or language.",
        )
    return voice["id"], voice["provider_voice_id"]


@router.post(
    "/jobs",
    status_code=201,
    response_model=JobOut,
    responses={
        **_UNAUTHENTICATED,
        **_CREDITS,
        **_UNCONFIRMED,
        404: {"model": ErrorOut},  # M5: script_not_found, voice_not_found
        **_INVALID,
        429: {"model": ErrorOut},  # M5: daily_limit_reached is checked at approval, not here
        501: {"model": ErrorOut},
        503: {"model": ErrorOut},  # M5.6: recording_unavailable (ffmpeg missing on the server)
    },
)
async def create_job(
    request: Request,
    user: PayingUser,  # 401, 403, then 402, ahead of input validation and the upload read
    image: UploadFile = File(...),
    # Exactly one of `script` (pasted text) or `script_id` (a saved script, T-505) is used.
    script: Annotated[str | None, Form()] = None,
    language: Annotated[str | None, Form()] = None,
    # M5 contract (T-500). Consent is required (T-502, R-14, D-045). The others answer 501 until
    # built: banners (T-509), a saved voice (T-516). See docs/M5-PLAN.md.
    consent: Annotated[bool | None, Form()] = None,
    consent_version: Annotated[str | None, Form()] = None,
    script_id: Annotated[str | None, Form()] = None,
    start_template_id: Annotated[str | None, Form()] = None,
    end_template_id: Annotated[str | None, Form()] = None,
    voice_from_job_id: Annotated[str | None, Form()] = None,
    # M5.6 voice choice (T-577): rules in `_check_voice_choice`.
    voice_kind: Annotated[str | None, Form()] = None,
    voice_preset_id: Annotated[str | None, Form()] = None,
    voice_recording: UploadFile | None = None,
    voice_consent: Annotated[bool | None, Form()] = None,
    voice_consent_version: Annotated[str | None, Form()] = None,
    # M5.7 (D-079): the caller's cloned voice, with `voice_kind=my_voice`.
    my_voice_id: Annotated[str | None, Form()] = None,
) -> JobOut:
    # Templates and a saved voice stay unbuilt. With `voice_kind` a `voice_from_job_id` is the
    # 422 below, once the earlier checks have passed.
    if (
        start_template_id is not None
        or end_template_id is not None
        or (voice_from_job_id is not None and voice_kind is None)
    ):
        raise ApiError(501, "This is not built yet.", "not_implemented")
    settings = _settings(request)
    # R-14, D-045: no consent, no job. Checked after 401/403/402 and before the image is read, so
    # nothing is charged or stored when it fails.
    if consent is not True:
        raise ApiError(
            422,
            "Confirm you have permission to use this photo.",
            "consent_required",
            {"consent": "Tick the box to confirm you have permission to use this photo."},
        )
    if consent_version != settings.consent_version:
        raise ApiError(
            422,
            "The consent wording has changed. Reload the page and try again.",
            "consent_outdated",
            {"consent": "The consent wording has changed. Reload the page to see it."},
        )
    # R-43, R-51: a saved script supplies its own text and language (a sent `language` is ignored,
    # so the job always matches what was saved). Missing, deleted and another user's all answer
    # the same 404 (R-12). With neither field there is nothing to say: 422 on `script`.
    if script_id is not None:
        saved = script_library.get_script(_service(request).store.engine, user.id, script_id)
        if saved is None:
            raise ApiError(404, "Script not found.", "script_not_found")
        script, language = saved.text, saved.language
    elif script is None:
        message = "Write a script, or choose one from My scripts."
        raise ApiError(422, message, "validation_error", {"script": message})
    if language is None:
        message = "Choose the language of the script."
        raise ApiError(422, message, "validation_error", {"language": message})
    recording = await _check_voice_choice(
        settings,
        language,
        voice_kind=voice_kind,
        voice_preset_id=voice_preset_id,
        voice_recording=voice_recording,
        voice_consent=voice_consent,
        voice_consent_version=voice_consent_version,
        voice_from_job_id=voice_from_job_id,
        my_voice_id=my_voice_id,
    )
    my_voice = (
        _check_my_voice(request, user, language, my_voice_id) if voice_kind == "my_voice" else None
    )
    limit = settings.max_image_mb * 1024 * 1024
    raw = await image.read(limit + 1)  # never buffer more than the limit
    if recording is not None:
        # D-072, D-073: the spoken voice is the audio; the job starts at audio_ready, with the
        # voice charge and the job row committed together. No provider call.
        job = _service(request).create_spoken_job(
            user.id,
            raw,
            script,
            language,
            consent_version,
            recording,
            voice_consent_version or "",
        )
        return _public(request, job)
    job = _service(request).create_job(
        user.id,
        raw,
        script,
        language or "",
        consent_version,
        voice_preset_id=voice_preset_id if voice_kind == "preset" else None,
        my_voice=my_voice,
    )
    return _public(request, job)


@router.get(
    "/jobs",
    response_model=JobsOut,
    responses={**_UNAUTHENTICATED, **_INVALID},
    summary="The caller's jobs, newest first (T-501)",
)
def list_jobs(
    request: Request,
    user: User,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    status: Literal["all", "ready", "in_progress", "failed"] = "all",
    q: Annotated[str | None, Query(max_length=200)] = None,
) -> JobsOut:
    statuses = _STATUS_FILTERS[status]
    jobs, total = _service(request).store.list_owned(user.id, page, page_size, statuses, q)
    return JobsOut(
        items=[
            JobSummaryOut(
                id=j["id"],
                status=j["status"],
                language=j["language"],
                script_excerpt=j["script"][:120],
                audio_duration_seconds=j["audio_duration_seconds"],
                failure_kind=_failure_kind(j),
                video_expired=_video_expired(j),
                created_at=j["created_at"],
                updated_at=j["updated_at"],
            )
            for j in jobs
        ],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/voices",
    response_model=SavedVoicesOut,
    responses={**_UNAUTHENTICATED, 501: {"model": ErrorOut}},
    summary="Voices from the caller's failed jobs that can start a new job (T-516, D-043)",
)
def list_saved_voices(request: Request, user: User) -> SavedVoicesOut:
    raise ApiError(501, "This is not built yet.", "not_implemented")


@router.get("/jobs/{job_id}", response_model=JobOut, responses=_NOT_FOUND)
def get_job(request: Request, user: User, job_id: str) -> JobOut:
    return _public(request, _load(request, user, job_id))


@router.post(
    "/jobs/{job_id}/approve",
    response_model=JobOut,
    responses={
        **_NOT_FOUND,
        **_CREDITS,
        **_UNCONFIRMED,
        409: {"model": ErrorOut},
        429: {"model": ErrorOut},  # daily_limit_reached outside production (D-046, T-503)
    },
)
async def approve(
    request: Request, user: User, job_id: str, body: ApproveIn | None = None
) -> JobOut:
    _load(request, user, job_id)  # 404 first, so another user's job id is never confirmed
    _require_confirmed_email(user)
    settings = _settings(request)
    banner_id = body.banner_id if body else None
    speaker_name, name_error = clean_card_text(
        body.speaker_name if body else None, "speaker_name", "The name", SPEAKER_NAME_MAX
    )
    if name_error:
        raise ApiError(422, name_error, "validation_error", {"speaker_name": name_error})
    banner_file = None
    if settings.banners_enabled:
        # D-067: a video cannot be made without one of the caller's own banners.
        if not banner_id:
            message = "Choose a banner to make this video."
            raise ApiError(422, message, "validation_error", {"banner_id": message})
        banner_file = banner_library.get_owned_file(
            _service(request).store.engine, user.id, banner_id, settings.data_dir
        )
        if banner_file is None:
            raise ApiError(
                404, "We could not find that banner. Choose another one.", "banner_not_found"
            )
    else:
        banner_id = None
    credit = account_service.get_credit(_service(request).store.engine, user.id)
    job = _service(request).approve_audio(
        user.id, job_id, banner_id, banner_file, speaker_name=speaker_name, credit=credit
    )
    return _public(request, job)


def _file(request: Request, user: CurrentUser, job_id: str, column: str) -> FileResponse:
    job = _load(request, user, job_id)
    if not job[column]:
        raise ApiError(404, "Not available yet.", "not_available_yet")
    return FileResponse(_service(request).job_dir(job_id) / job[column])


@router.get("/jobs/{job_id}/image", response_class=FileResponse, responses=_NOT_FOUND)
def get_image(request: Request, user: User, job_id: str) -> FileResponse:
    """The job's photo as it is used for the video: re-encoded, turned upright, and made portrait
    if it was not (D-084), so the customer can see it before approving."""
    return _file(request, user, job_id, "image_file")


@router.get("/jobs/{job_id}/audio", response_class=FileResponse, responses=_NOT_FOUND)
def get_audio(request: Request, user: User, job_id: str) -> FileResponse:
    return _file(request, user, job_id, "audio_file")


@router.get(
    "/jobs/{job_id}/video",
    response_class=FileResponse,
    responses={
        **_NOT_FOUND,
        302: {"description": "Redirect to the provider's link to the video (D-065)."},
        410: {"model": ErrorOut},  # video_expired: the provider deleted it after 30 days
    },
)
def get_video(request: Request, user: User, job_id: str) -> Response:
    """The job's video: a 302 to a short-lived signed S3 link (owner, 2026-11-17), the
    provider's link for older jobs (D-065, R-24, R-74), or our file (mock mode), while it lives.
    Ownership is checked first, so another user's job is 404 (R-12). The signed link is only
    ever sent as this redirect, never in JSON."""
    job = _load(request, user, job_id)
    if job["video_key"] and not job["video_file"]:
        if _video_expired(job):
            message = "This video has expired. Videos are kept for 30 days."
            raise ApiError(410, message, "video_expired")
        storage = _service(request).storage
        if storage is None:
            # Stored in S3 but this server has no bucket configured: a deployment mistake.
            log.error("job %s has a stored video but no video storage is configured", job_id)
            raise ApiError(404, "Not available yet.", "not_available_yet")
        link = storage.url(job["video_key"], filename=f"frameforge-video-{job_id}.mp4")
        return RedirectResponse(link, status_code=302)
    if job["video_url"] and not job["video_file"]:
        if _video_expired(job):
            message = "This video has expired. Videos are kept for 30 days."
            raise ApiError(410, message, "video_expired")
        return RedirectResponse(job["video_url"], status_code=302)
    if not job["video_file"]:
        raise ApiError(404, "Not available yet.", "not_available_yet")
    return FileResponse(_service(request).job_dir(job_id) / job["video_file"])
