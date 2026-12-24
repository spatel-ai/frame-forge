"""YouTube video pipeline routes mounted at `/api/v1/youtube`."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, Header, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse
from pydantic import ValidationError

from ..auth.deps import CurrentUser, current_user
from ..core.errors import ApiError, ErrorOut
from ..jobs.routes import _require_confirmed_email as require_confirmed_email
from .character_gallery import GalleryCharacter, gallery
from .character_refs import MAX_REFERENCES, PictureFile
from .scheduler import YouTubeScheduler
from .schemas import (
    CreateCharacterJobIn,
    CreatePredefinedCharacterJobIn,
    CreateYouTubeJobIn,
    CreateYouTubeScheduleIn,
    EditYouTubeJobIn,
    PredefinedCharacterListOut,
    PredefinedCharacterOut,
    YouTubeConfigOut,
    YouTubeJobListOut,
    YouTubeJobOut,
    YouTubeQueueStatsOut,
    YouTubeScenesOut,
    YouTubeScheduleListOut,
    YouTubeScheduleOut,
)
from .service import YouTubeService

router = APIRouter(prefix="/api/v1/youtube", tags=["youtube"])

User = Annotated[CurrentUser, Depends(current_user)]
_ERR: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorOut},
    404: {"model": ErrorOut},
    422: {"model": ErrorOut},
}
_MAX_IDEMPOTENCY_KEY = 64


def _service(request: Request) -> YouTubeService:
    return request.app.state.youtube


def _clean_key(idempotency_key: str | None) -> str | None:
    if idempotency_key is None:
        return None
    clean_key = idempotency_key.strip()
    if not 1 <= len(clean_key) <= _MAX_IDEMPOTENCY_KEY:
        raise ApiError(
            422,
            f"Idempotency-Key must be 1 to {_MAX_IDEMPOTENCY_KEY} characters.",
            "validation_error",
            {"idempotency_key": f"Must be 1 to {_MAX_IDEMPOTENCY_KEY} characters."},
        )
    return clean_key


@router.get("/config", response_model=YouTubeConfigOut, responses={401: _ERR[401]})
def get_youtube_config(request: Request, user: User) -> YouTubeConfigOut:
    _ = user
    return _service(request).config()


@router.get("/queue-stats", response_model=YouTubeQueueStatsOut, responses={401: _ERR[401]})
def get_queue_stats(request: Request, user: User) -> YouTubeQueueStatsOut:
    _ = user
    return _service(request).queue_stats()


@router.post(
    "/jobs",
    status_code=202,
    response_model=YouTubeJobOut,
    responses={
        401: _ERR[401],
        402: {"model": ErrorOut},
        403: {"model": ErrorOut},
        422: {"model": ErrorOut},
        503: {"model": ErrorOut},
    },
)
def create_youtube_job(
    request: Request,
    user: User,
    payload: CreateYouTubeJobIn,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> YouTubeJobOut:
    clean_key = _clean_key(idempotency_key)
    service = _service(request)
    if service.settings.environment == "production":
        require_confirmed_email(user)
    job = service.enqueue(user.id, payload, idempotency_key=clean_key)
    return service.to_out(job)


@router.get("/jobs", response_model=YouTubeJobListOut, responses={401: _ERR[401], 422: _ERR[422]})
def list_youtube_jobs(request: Request, user: User, archived: bool = False) -> YouTubeJobListOut:
    """The newest 50 jobs; `archived=true` gives the archived ones instead (D-105)."""
    service = _service(request)
    rows = service.store.list_for_user(user.id, archived=archived)
    return YouTubeJobListOut(items=[service.to_out(r) for r in rows])


# ---- Character Studio: a video with one character given as pictures -----------------------------
# Only creating and listing are separate. Status, video, cancel and archive are the job routes here.


@router.post(
    "/character-jobs",
    status_code=202,
    response_model=YouTubeJobOut,
    responses={
        401: _ERR[401],
        402: {"model": ErrorOut},
        403: {"model": ErrorOut},
        422: {"model": ErrorOut},
        503: {"model": ErrorOut},
    },
)
def create_character_job(
    request: Request,
    user: User,
    main_image: Annotated[UploadFile, File(description="PNG, JPEG or WebP, up to 10 MB.")],
    prompt: Annotated[str, Form(description="The story.")],
    rights_confirmed: Annotated[
        bool, Form(description="Must be true: the customer may use these pictures.")
    ],
    reference_images: Annotated[
        list[UploadFile] | None, File(description="Up to 8 more pictures of the same character.")
    ] = None,
    reference_labels: Annotated[
        list[str] | None, Form(description='What each one shows, in order, e.g. "Left view".')
    ] = None,
    target_duration_seconds: Annotated[int, Form(description="15 or 30.")] = 30,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> YouTubeJobOut:
    """Checks every picture first: a bad file is a 422 naming it (`main_image` or
    `reference_images.<index>`), and nothing is queued or charged."""
    pictures = reference_images or []
    if len(pictures) > MAX_REFERENCES:
        raise ApiError(
            422,
            f"Add up to {MAX_REFERENCES} more pictures.",
            "validation_error",
            {"reference_images": f"Add up to {MAX_REFERENCES} more pictures."},
        )
    try:
        payload = CreateCharacterJobIn.model_validate(
            {
                "reference_labels": reference_labels or [],
                "prompt": prompt,
                "target_duration_seconds": target_duration_seconds,
                "rights_confirmed": rights_confirmed,
            }
        )
    except ValidationError as exc:
        raise RequestValidationError(exc.errors()) from None
    clean_key = _clean_key(idempotency_key)
    service = _service(request)
    if service.settings.environment == "production":
        require_confirmed_email(user)
    main, *others = (PictureFile(p.filename or "", p.file) for p in (main_image, *pictures))
    job = service.enqueue_character(user.id, payload, main, others, idempotency_key=clean_key)
    return service.to_out(job)


@router.get("/character-jobs", response_model=YouTubeJobListOut, responses={401: _ERR[401]})
def list_character_jobs(request: Request, user: User) -> YouTubeJobListOut:
    service = _service(request)
    rows = service.store.list_for_user(user.id, character=True)
    return YouTubeJobListOut(items=[service.to_out(r) for r in rows])


def _gallery_character(character_id: str) -> GalleryCharacter:
    character = gallery().get(character_id)
    if character is None:
        raise ApiError(404, "We could not find that character.", "character_not_found")
    return character


@router.get("/characters", response_model=PredefinedCharacterListOut, responses={401: _ERR[401]})
def list_predefined_characters(user: User) -> PredefinedCharacterListOut:
    """The gallery of ready-made characters."""
    _ = user
    return PredefinedCharacterListOut(
        items=[
            PredefinedCharacterOut(
                id=c.id,
                name=c.name,
                description=c.description,
                thumbnail_url=f"/api/v1/youtube/characters/{c.id}/thumbnail",
                sheet_url=f"/api/v1/youtube/characters/{c.id}/sheet",
                pictures=[p.label for p in c.pictures],
            )
            for c in gallery().values()
        ]
    )


@router.get("/characters/{character_id}/thumbnail", responses=_ERR)
def get_character_thumbnail(user: User, character_id: str) -> FileResponse:
    _ = user
    return FileResponse(_gallery_character(character_id).thumbnail, media_type="image/webp")


@router.get("/characters/{character_id}/sheet", responses=_ERR)
def get_character_sheet(user: User, character_id: str) -> FileResponse:
    _ = user
    return FileResponse(_gallery_character(character_id).sheet, media_type="image/webp")


@router.post(
    "/characters/{character_id}/jobs",
    status_code=202,
    response_model=YouTubeJobOut,
    responses={
        **_ERR,
        402: {"model": ErrorOut},
        403: {"model": ErrorOut},
        422: {"model": ErrorOut},
        503: {"model": ErrorOut},
    },
)
def create_predefined_character_job(
    request: Request,
    user: User,
    character_id: str,
    payload: CreatePredefinedCharacterJobIn,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> YouTubeJobOut:
    """A Character Studio video whose main character is one from the gallery."""
    character = _gallery_character(character_id)
    clean_key = _clean_key(idempotency_key)
    service = _service(request)
    if service.settings.environment == "production":
        require_confirmed_email(user)
    job = service.enqueue_predefined_character(
        user.id, payload, character, idempotency_key=clean_key
    )
    return service.to_out(job)


@router.get("/jobs/{job_id}", response_model=YouTubeJobOut, responses=_ERR)
def get_youtube_job(request: Request, user: User, job_id: str) -> YouTubeJobOut:
    service = _service(request)
    job = service.store.get_owned(job_id, user.id)
    if job is None:
        raise ApiError(404, "We could not find that YouTube video job.", "job_not_found")
    return service.to_out(job, full_progress=True)


@router.get("/jobs/{job_id}/video", response_class=FileResponse, responses=_ERR)
def download_youtube_video(request: Request, user: User, job_id: str) -> FileResponse:
    service = _service(request)
    job = service.store.get_owned(job_id, user.id)
    if job is None or not job.get("output_file"):
        raise ApiError(404, "This video is not ready yet.", "video_not_found")
    path = service.job_dir(job_id) / job["output_file"]
    if not path.is_file():
        raise ApiError(404, "This video file is missing.", "video_not_found")
    return FileResponse(path, media_type="video/mp4", filename=f"youtube-{job_id}.mp4")


# D-105: a video is never deleted. A finished one is archived (and can be restored); one that
# has not started is cancelled, which returns its credits.
@router.post(
    "/jobs/{job_id}/archive",
    response_model=YouTubeJobOut,
    responses={**_ERR, 409: {"model": ErrorOut}},
)
def archive_youtube_job(request: Request, user: User, job_id: str) -> YouTubeJobOut:
    return _service(request).archive_job(user.id, job_id)


@router.post(
    "/jobs/{job_id}/restore",
    response_model=YouTubeJobOut,
    responses={**_ERR, 409: {"model": ErrorOut}},
)
def restore_youtube_job(request: Request, user: User, job_id: str) -> YouTubeJobOut:
    return _service(request).restore_job(user.id, job_id)


@router.post(
    "/jobs/{job_id}/cancel",
    response_model=YouTubeJobOut,
    responses={**_ERR, 409: {"model": ErrorOut}},
)
def cancel_youtube_job(request: Request, user: User, job_id: str) -> YouTubeJobOut:
    return _service(request).cancel_job(user.id, job_id)


# D-106: edit a finished video scene by scene. The edit is a new, free video; the original stays.
@router.get(
    "/jobs/{job_id}/scenes",
    response_model=YouTubeScenesOut,
    responses={**_ERR, 409: {"model": ErrorOut}},
)
def list_youtube_scenes(request: Request, user: User, job_id: str) -> YouTubeScenesOut:
    return _service(request).list_scenes(user.id, job_id)


@router.get(
    "/jobs/{job_id}/scenes/{index}/picture",
    response_class=FileResponse,
    responses={**_ERR, 409: {"model": ErrorOut}},
)
def youtube_scene_picture(request: Request, user: User, job_id: str, index: int) -> FileResponse:
    path = _service(request).scene_picture(user.id, job_id, index)
    return FileResponse(
        path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"}
    )


@router.post(
    "/jobs/{job_id}/edit",
    response_model=YouTubeJobOut,
    status_code=202,
    responses={**_ERR, 409: {"model": ErrorOut}},
)
def edit_youtube_job(
    request: Request, user: User, job_id: str, payload: EditYouTubeJobIn
) -> YouTubeJobOut:
    service = _service(request)
    return service.to_out(service.edit_job(user.id, job_id, payload))


# ---- Scheduled prompts (D-089): run a YouTube prompt at a set time, once or repeating ---------


def _scheduler(request: Request) -> YouTubeScheduler:
    return request.app.state.youtube_scheduler


@router.post(
    "/schedules",
    status_code=201,
    response_model=YouTubeScheduleOut,
    responses={401: _ERR[401], 403: {"model": ErrorOut}, 422: _ERR[422]},
)
def create_youtube_schedule(
    request: Request, user: User, payload: CreateYouTubeScheduleIn
) -> YouTubeScheduleOut:
    scheduler = _scheduler(request)
    if scheduler.settings.environment == "production":
        require_confirmed_email(user)
    return scheduler.to_out(scheduler.create(user.id, payload))


@router.get("/schedules", response_model=YouTubeScheduleListOut, responses={401: _ERR[401]})
def list_youtube_schedules(request: Request, user: User) -> YouTubeScheduleListOut:
    scheduler = _scheduler(request)
    return YouTubeScheduleListOut(
        items=[scheduler.to_out(r) for r in scheduler.store.list_for_user(user.id)]
    )


@router.get("/schedules/{schedule_id}", response_model=YouTubeScheduleOut, responses=_ERR)
def get_youtube_schedule(request: Request, user: User, schedule_id: str) -> YouTubeScheduleOut:
    scheduler = _scheduler(request)
    row = scheduler.store.get_owned(schedule_id, user.id)
    if row is None:
        raise ApiError(404, "We could not find that schedule.", "schedule_not_found")
    return scheduler.to_out(row)


@router.delete("/schedules/{schedule_id}", status_code=204, responses=_ERR)
def delete_youtube_schedule(request: Request, user: User, schedule_id: str) -> Response:
    """Stop and remove a schedule. Jobs it already started are kept."""
    if not _scheduler(request).store.delete_owned(schedule_id, user.id):
        raise ApiError(404, "We could not find that schedule.", "schedule_not_found")
    return Response(status_code=204)
