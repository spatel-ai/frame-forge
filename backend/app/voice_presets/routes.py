"""Voice preset routes, mounted under /api/v1 (M5.6, T-571 stub; built in a later task)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse

from ..auth.deps import CurrentUser, current_user
from ..core.errors import ApiError, ErrorOut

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
        501: {"model": ErrorOut},
    },
    summary="A preset voice's stored sample clip; never calls the provider",
)
def get_sample(user: User, preset_id: str, language: Annotated[str, Query()]) -> FileResponse:
    raise ApiError(501, "This is not built yet.", "not_implemented")
