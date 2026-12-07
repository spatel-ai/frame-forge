"""Declared shapes for the voice choice (M5.6, T-571). `ConfigOut.voice_options` uses these."""

from typing import Literal

from pydantic import BaseModel

from ..my_voices.schemas import CloneOptionsOut


class VoicePresetOut(BaseModel):
    id: str
    name: str
    gender: Literal["female", "male"]
    # The provider's one-word description of how the voice sounds ("Firm"); "" when unknown.
    style: str = ""
    # Languages the preset can speak a script in, and those with a stored sample clip.
    languages: list[str]
    sample_languages: list[str]


class SpokenVoiceOut(BaseModel):
    """The customer's own recorded voice (Punjabi first)."""

    languages: list[str]
    consent_text: str
    consent_version: str
    max_seconds: float


class VoiceOptionsOut(BaseModel):
    presets: list[VoicePresetOut]
    # Language -> the sentence each sample clip speaks.
    sample_texts: dict[str, str]
    spoken: SpokenVoiceOut
    # M5.7 (D-079): cloning your own voice; null when cloning is turned off.
    clone: CloneOptionsOut | None = None
