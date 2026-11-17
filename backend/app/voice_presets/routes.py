"""Voice preset routes, mounted under /api/v1 (M5.6, T-579). Playing a sample never calls the
provider (D-074): the clips are made once by `python -m app.voice_presets.make_samples`."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse

from ..auth.deps import CurrentUser, current_user
from ..core.config import Settings
from ..core.errors import ApiError, ErrorOut
from .service import sample_path

router = APIRouter(prefix="/api/v1/voice-presets", tags=["voice-presets"])

User = Annotated[CurrentUser, Depends(current_user)]


@router.get(
    "/{preset_id}/sample",
    response_class=FileResponse,
    responses={
        200: {"content": {"audio/wav": {}}, "description": "The stored sample clip."},
        401: {"model": ErrorOut},
        # voice_not_available: unknown preset or language; sample_not_found: clip not made yet.
        404: {"model": ErrorOut},
        422: {"model": ErrorOut},  # language missing
    },
    summary="A preset voice's stored sample clip; never calls the provider",
)
def get_sample(
    request: Request, user: User, preset_id: str, language: Annotated[str, Query()]
) -> FileResponse:
    settings: Settings = request.app.state.settings
    path = sample_path(settings, preset_id, language)
    if path is None:
        raise ApiError(404, "This voice is not available.", "voice_not_available")
    if not path.is_file():
        raise ApiError(404, "This sample is not ready yet.", "sample_not_found")
    return FileResponse(path, media_type="audio/wav")
