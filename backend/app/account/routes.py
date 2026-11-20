"""Account settings routes (D-085): the credit line shown on every closing card."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool

from ..auth.deps import CurrentUser, current_user
from ..core.errors import ApiError, ErrorOut
from . import service
from .schemas import CreditIn, CreditOut
from .text import clean_card_text, clean_phone

router = APIRouter(prefix="/api/v1/account", tags=["account"])

User = Annotated[CurrentUser, Depends(current_user)]
_E: dict[str, Any] = {"model": ErrorOut}


def _engine(request: Request) -> Engine:
    return request.app.state.service.store.engine


@router.get(
    "/credit",
    response_model=CreditOut,
    responses={401: _E},
    summary="The credit line shown on the closing card of this account's videos",
)
async def get_credit(request: Request, user: User) -> CreditOut:
    return CreditOut(**await run_in_threadpool(service.get_credit, _engine(request), user.id))


@router.put(
    "/credit",
    response_model=CreditOut,
    responses={401: _E, 422: _E},
    summary="Save the credit line; an empty name removes it from new videos",
)
async def put_credit(request: Request, user: User, body: CreditIn) -> CreditOut:
    name, e_name = clean_card_text(body.name, "name", "The name", service.NAME_MAX)
    tagline, e_tag = clean_card_text(body.tagline, "tagline", "The tagline", service.TAGLINE_MAX)
    phone, e_phone = clean_phone(body.phone)
    fields = {k: v for k, v in (("name", e_name), ("phone", e_phone), ("tagline", e_tag)) if v}
    if not name and (phone or tagline) and "name" not in fields:
        fields["name"] = "Enter the name to show after “Created by”."
    if fields:
        raise ApiError(422, next(iter(fields.values())), "validation_error", fields)
    saved = await run_in_threadpool(
        service.save_credit, _engine(request), user.id, name, phone, tagline
    )
    return CreditOut(**saved)
