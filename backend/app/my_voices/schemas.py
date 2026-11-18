"""Response shapes for "My voices" (M5.7, T-591; docs/M5.6-PLAN.md, Release B interface sheet)."""

from typing import Literal

from pydantic import BaseModel

VoiceStatus = Literal["cloning", "ready", "failed", "needs_review"]


class MyVoiceOut(BaseModel):
    id: str
    name: str
    status: VoiceStatus
    languages: list[str]
    # Set when status is "failed" or "needs_review": what happened, for the customer.
    failure_reason: str | None
    created_at: str


class MyVoicesOut(BaseModel):
    voices: list[MyVoiceOut]  # newest first; deleted voices are left out
    max_voices: int
    # Voices that count against `max_voices`: not deleted and not failed.
    used: int


class CloneOptionsOut(BaseModel):
    """`/config` `voice_options.clone`; null when cloning is turned off."""

    languages: list[str]
    price_credits: int
    max_voices: int
    min_seconds: float
    max_seconds: float
    # Language -> the paragraph the customer reads aloud for the sample.
    sample_texts: dict[str, str]
    consent_text: str
    consent_version: str
