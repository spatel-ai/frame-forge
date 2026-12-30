"""YouTube video pipeline routes mounted at `/api/v1/youtube`."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import FileResponse

from ..auth.deps import CurrentUser, current_user
from ..core.errors import ApiError, ErrorOut
from ..jobs.routes import _require_confirmed_email as require_confirmed_email
from .scheduler import YouTubeScheduler
from .schemas import (
    CreateYouTubeJobIn,
    CreateYouTubeScheduleIn,
    EditYouTubeJobIn,
    YouTubeConfigOut,
    YouTubeJobListOut,
    YouTubeJobOut,
    YouTubeMakingOfOut,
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
    clean_key: str | None = None
    if idempotency_key is not None:
        clean_key = idempotency_key.strip()
        if not 1 <= len(clean_key) <= _MAX_IDEMPOTENCY_KEY:
            raise ApiError(
                422,
                f"Idempotency-Key must be 1 to {_MAX_IDEMPOTENCY_KEY} characters.",
                "validation_error",
                {"idempotency_key": f"Must be 1 to {_MAX_IDEMPOTENCY_KEY} characters."},
            )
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


# D-110: a video paused by Claude's usage limit goes on when the customer presses Continue.
@router.post(
    "/jobs/{job_id}/continue",
    response_model=YouTubeJobOut,
    responses={**_ERR, 409: {"model": ErrorOut}},
)
def continue_youtube_job(request: Request, user: User, job_id: str) -> YouTubeJobOut:
    return _service(request).continue_job(user.id, job_id)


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


# D-109: the Making-of page of a long video: its parts, their pictures and the drawings.
@router.get(
    "/jobs/{job_id}/making-of",
    response_model=YouTubeMakingOfOut,
    responses=_ERR,
)
def youtube_making_of(request: Request, user: User, job_id: str) -> YouTubeMakingOfOut:
    return _service(request).making_of(user.id, job_id)


@router.get(
    "/jobs/{job_id}/parts/{index}/pictures/{which}",
    response_class=FileResponse,
    responses=_ERR,
)
def youtube_part_picture(
    request: Request, user: User, job_id: str, index: int, which: str
) -> FileResponse:
    path = _service(request).part_picture(user.id, job_id, index, which)
    return FileResponse(
        path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"}
    )


@router.get(
    "/jobs/{job_id}/drawings/{drawing_id}",
    response_class=Response,
    responses=_ERR,
)
def youtube_drawing(request: Request, user: User, job_id: str, drawing_id: str) -> Response:
    svg = _service(request).drawing(user.id, job_id, drawing_id)
    # Claude's drawing, shown in <img> only; the policy stops it running or loading anything.
    return Response(
        svg,
        media_type="image/svg+xml",
        headers={
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=86400",
        },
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
