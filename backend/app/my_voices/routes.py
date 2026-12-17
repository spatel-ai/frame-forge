""" "My voices" routes, mounted under /api/v1/my-voices (M5.7, T-591; D-079). Login required; a
caller only ever sees their own voices, and another user's id is 404 `voice_not_found` (R-12).
When `cloning_enabled` is False every route answers 404."""

import logging
from datetime import timezone
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, Header, Request, Response, UploadFile
from fastapi.responses import FileResponse

from ..auth.deps import CurrentUser, current_user
from ..core.config import Settings
from ..core.errors import ApiError, ErrorOut
from ..jobs.routes import _require_confirmed_email as require_confirmed_email
from ..media.recording import RecordingError, RecordingToolMissing, prepare_recording
from .models import READY
from .schemas import MyVoiceOut, MyVoicesOut
from .service import MyVoiceService

log = logging.getLogger("avatar")

User = Annotated[CurrentUser, Depends(current_user)]

_ERR: dict[str, Any] = {"model": ErrorOut}
_OWNED: dict[int | str, dict[str, Any]] = {401: _ERR, 404: _ERR, 422: _ERR}

MAX_NAME = 40
MAX_IDEMPOTENCY_KEY = 64
_SAMPLE_CODES = {"recording_too_short": "sample_too_short", "recording_too_long": "sample_too_long"}


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _cloning_on(request: Request) -> None:
    if not _settings(request).cloning_enabled:
        raise ApiError(404, "Not found.", "not_found")


router = APIRouter(
    prefix="/api/v1/my-voices", tags=["my-voices"], dependencies=[Depends(_cloning_on)]
)


def _service(request: Request) -> MyVoiceService:
    return request.app.state.my_voices


def _out(voice: dict) -> MyVoiceOut:
    return MyVoiceOut(
        id=voice["id"],
        name=voice["name"],
        status=voice["status"],
        languages=[lang for lang in voice["languages"].split(",") if lang],
        failure_reason=voice["failure_reason"],
        created_at=voice["created_at"].astimezone(timezone.utc).isoformat(timespec="seconds"),
    )


def _invalid(code: str, field: str, message: str) -> ApiError:
    return ApiError(422, message, code, {field: message})


@router.get("", response_model=MyVoicesOut, responses={401: _ERR, 404: _ERR})
def list_my_voices(request: Request, user: User) -> MyVoicesOut:
    found, used = _service(request).list_owned(user.id)
    return MyVoicesOut(
        voices=[_out(v) for v in found],
        max_voices=_settings(request).max_cloned_voices,
        used=used,
    )


@router.post(
    "",
    status_code=202,
    response_model=MyVoiceOut,
    responses={401: _ERR, 402: _ERR, 403: _ERR, 404: _ERR, 422: _ERR, 503: _ERR},
    summary="Clone a voice from a recorded sample (150 credits); the clone runs in the background",
)
async def create_my_voice(
    request: Request,
    user: User,
    # All optional here and checked below, so each refusal has its own code and field.
    name: Annotated[str | None, Form()] = None,
    sample: UploadFile | None = None,
    voice_consent: Annotated[bool | None, Form()] = None,
    voice_consent_version: Annotated[str | None, Form()] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> MyVoiceOut:
    settings = _settings(request)
    service = _service(request)
    clean_key: str | None = None
    if idempotency_key is not None:
        clean_key = idempotency_key.strip()
        if not 1 <= len(clean_key) <= MAX_IDEMPOTENCY_KEY:
            raise _invalid(
                "validation_error",
                "idempotency_key",
                f"Idempotency-Key must be 1 to {MAX_IDEMPOTENCY_KEY} characters.",
            )
    # D-073: own voice only, with the clone consent (its own wording and version). The form
    # fields keep the interface sheet's names.
    if voice_consent is not True:
        raise _invalid(
            "voice_consent_required",
            "voice_consent",
            "Confirm this is your own voice and you agree to a copy of it being made.",
        )
    if voice_consent_version != settings.clone_consent_version:
        raise _invalid(
            "voice_consent_outdated",
            "voice_consent",
            "The voice consent wording has changed. Reload the page and try again.",
        )
    # Same rule as making a video: a confirmed email (403 email_not_verified),
    # unless the local development + mock-provider testing exception is explicitly enabled.
    if not settings.allows_unverified_voice_cloning:
        require_confirmed_email(user)
    clean_name = (name or "").strip()
    if not 1 <= len(clean_name) <= MAX_NAME:
        raise _invalid(
            "validation_error", "name", f"Give the voice a name of 1 to {MAX_NAME} characters."
        )
    if clean_key is not None:
        existing = service.get_by_idempotency_key(user.id, clean_key)
        if existing is not None:
            return _out(existing)
    service.check_cap(user.id)  # early answer; checked again under the wallet lock
    if sample is None:
        raise _invalid("validation_error", "sample", "Record a sample of your voice.")
    max_bytes = settings.max_recording_mb * 1024 * 1024
    data = await sample.read(max_bytes + 1)  # never buffer more than the limit
    try:
        recording = await prepare_recording(
            data,
            min_seconds=settings.min_clone_seconds,
            max_seconds=settings.max_clone_seconds,
            max_bytes=max_bytes,
        )
    except RecordingError as exc:
        code = _SAMPLE_CODES.get(exc.code, exc.code)
        if code == "sample_too_short":
            message = (
                f"The sample is too short. Read the whole paragraph aloud: at least "
                f"{settings.min_clone_seconds:.0f} seconds."
            )
        elif code == "sample_too_long":
            message = f"The sample is longer than {settings.max_clone_seconds:.0f} seconds."
        else:
            message = exc.message
        raise _invalid(code, "sample", message) from None
    except RecordingToolMissing:
        log.error("voice sample refused: ffprobe or ffmpeg is not installed on the server")
        raise ApiError(
            503,
            "Making a voice is not available right now. Please try again later.",
            "recording_unavailable",
        ) from None
    voice = service.create(
        user.id, clean_name, recording, settings.clone_consent_version, idempotency_key=clean_key
    )
    return _out(voice)


@router.get("/{voice_id}", response_model=MyVoiceOut, responses=_OWNED)
def get_my_voice(request: Request, user: User, voice_id: str) -> MyVoiceOut:
    return _out(_service(request).get_owned(user.id, voice_id))


_MEDIA_TYPES = {"wav": "audio/wav", "mp3": "audio/mpeg", "flac": "audio/flac"}


@router.get(
    "/{voice_id}/preview",
    response_class=FileResponse,
    responses={
        200: {"content": {"audio/wav": {}}, "description": "The clip spoken right after cloning."},
        **_OWNED,
    },
)
def get_my_voice_preview(request: Request, user: User, voice_id: str) -> FileResponse:
    service = _service(request)
    voice = service.get_owned(user.id, voice_id)
    preview = voice["preview_file"]
    path = service.voice_dir(voice_id) / preview if preview else None
    if voice["status"] != READY or path is None or not path.is_file():
        raise ApiError(404, "This voice has no preview yet.", "preview_not_found")
    extension = path.suffix.lstrip(".").lower()
    return FileResponse(
        path,
        media_type=_MEDIA_TYPES.get(extension, "application/octet-stream"),
        headers={"Cache-Control": "private"},
    )


@router.delete(
    "/{voice_id}",
    status_code=204,
    response_class=Response,
    # 409 voice_busy: the voice is still cloning (T-596).
    responses={**_OWNED, 409: _ERR},
)
def delete_my_voice(request: Request, user: User, voice_id: str) -> Response:
    _service(request).delete(user.id, voice_id)
    return Response(status_code=204)
