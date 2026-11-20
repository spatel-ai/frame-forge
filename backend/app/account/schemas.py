from pydantic import BaseModel


class CreditIn(BaseModel):
    """The account's credit line (D-085). An empty `name` removes the credit from new videos;
    `phone` and `tagline` are optional."""

    name: str | None = None
    phone: str | None = None
    tagline: str | None = None


class CreditOut(BaseModel):
    name: str | None
    phone: str | None
    tagline: str | None
