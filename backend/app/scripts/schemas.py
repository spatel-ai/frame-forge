"""Script library and idea-to-script generation schemas (T-500, US-049)."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

BeatName = Literal["hook", "setup", "turn", "payoff"]
EXPECTED_BEAT_ORDER: tuple[BeatName, ...] = ("hook", "setup", "turn", "payoff")
MIN_DURATION_SECONDS = 10.0
MAX_DURATION_SECONDS = 20.0
MAX_WORDS_PER_SECOND = 3.0
_WORD_RE = re.compile(r"\S+")


class ScriptIn(BaseModel):
    """A script saved on its own from My scripts (owner request, 2026-11-17, R1 test order)."""

    language: str
    text: str


class ScriptOut(BaseModel):
    id: str
    language: str
    text: str
    created_at: str
    last_used_at: str


class ScriptsOut(BaseModel):
    items: list[ScriptOut]  # most recently used first
    total: int
    page: int
    page_size: int


def count_spoken_words(lines: list[ScriptLineOut]) -> int:
    """Count spoken words across dialogue lines for pace verification."""
    return sum(len(_WORD_RE.findall(line.text)) for line in lines)


class GenerateScriptIn(BaseModel):
    """Customer input for turning one idea into a validated script and shot list."""

    idea: str = Field(min_length=3, max_length=1000)
    language: str = Field(default="English", min_length=1, max_length=32)
    use_sonnet_draft: bool = False


class CharacterBibleOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    personality: str = Field(min_length=1, max_length=300)
    visual_spec: str = Field(min_length=1, max_length=400)
    voice_direction: str = Field(min_length=1, max_length=300)

    @field_validator("name", "personality", "visual_spec", "voice_direction")
    @classmethod
    def _non_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned


class BeatOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    beat: BeatName
    start_seconds: float = Field(ge=0.0, le=MAX_DURATION_SECONDS)
    end_seconds: float = Field(gt=0.0, le=MAX_DURATION_SECONDS)
    summary: str = Field(min_length=1, max_length=400)

    @model_validator(mode="after")
    def _valid_window(self) -> BeatOut:
        if self.end_seconds <= self.start_seconds:
            raise ValueError(f"Beat {self.beat!r} end_seconds must exceed start_seconds.")
        if not self.summary.strip():
            raise ValueError(f"Beat {self.beat!r} summary must not be blank.")
        return self


class ScriptLineOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    speaker: str = Field(min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=800)
    beat: BeatName

    @field_validator("speaker", "text")
    @classmethod
    def _non_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned


class ShotOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scene_number: int = Field(ge=1, le=30)
    beat: BeatName
    duration_seconds: float = Field(gt=0.0, le=MAX_DURATION_SECONDS)
    shot_size: str = Field(min_length=1, max_length=80)
    camera_move: str = Field(min_length=1, max_length=120)
    on_screen_text: str = Field(max_length=120)
    dialogue_line: str = Field(min_length=1, max_length=800)
    sfx: str = Field(min_length=1, max_length=200)
    transition: str = Field(min_length=1, max_length=80)
    caption_safe_zone: str = Field(min_length=1, max_length=200)


class PublishingCopyOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=160)
    description: str = Field(min_length=1, max_length=600)
    hashtags: list[str] = Field(min_length=1, max_length=15)
    cover_text: str = Field(min_length=1, max_length=80)


class GeneratedScriptPlan(BaseModel):
    """Strict validated script and shot list returned by Claude (US-049)."""

    model_config = ConfigDict(extra="forbid")

    language: str = Field(min_length=1, max_length=32)
    total_duration_seconds: float = Field(allow_inf_nan=False)
    character_bible: CharacterBibleOut
    beats: list[BeatOut] = Field(min_length=4, max_length=4)
    script_lines: list[ScriptLineOut] = Field(min_length=1, max_length=30)
    shot_list: list[ShotOut] = Field(min_length=1, max_length=30)
    publishing_copy: PublishingCopyOut

    @model_validator(mode="after")
    def _validate_structure_duration_and_pace(self) -> GeneratedScriptPlan:
        if not (MIN_DURATION_SECONDS <= self.total_duration_seconds <= MAX_DURATION_SECONDS):
            raise ValueError(
                f"total_duration_seconds ({self.total_duration_seconds}) must be between "
                f"{MIN_DURATION_SECONDS} and {MAX_DURATION_SECONDS} seconds."
            )

        beat_order = tuple(b.beat for b in self.beats)
        if beat_order != EXPECTED_BEAT_ORDER:
            raise ValueError(f"beats must follow {EXPECTED_BEAT_ORDER}, got {beat_order}.")

        hook, _, _, payoff = self.beats
        if abs(hook.start_seconds - 0.0) > 0.05 or hook.end_seconds > 2.5:
            raise ValueError("Hook beat must cover roughly 0-2 s.")
        payoff_duration = payoff.end_seconds - payoff.start_seconds
        if payoff_duration < 1.5 or payoff_duration > 4.5:
            raise ValueError("Payoff beat must occupy the last 2-4 s.")
        if abs(payoff.end_seconds - self.total_duration_seconds) > 0.15:
            raise ValueError("Payoff beat end_seconds must match total_duration_seconds.")

        for idx in range(1, len(self.beats)):
            prev_end = self.beats[idx - 1].end_seconds
            cur_start = self.beats[idx].start_seconds
            if abs(cur_start - prev_end) > 0.1:
                raise ValueError(
                    f"Beat {self.beats[idx].beat!r} must start when previous beat ends."
                )

        shot_sum = sum(shot.duration_seconds for shot in self.shot_list)
        if abs(shot_sum - self.total_duration_seconds) > 0.15:
            raise ValueError(
                f"Sum of shot_list durations ({shot_sum:.2f} s) must match "
                f"total_duration_seconds ({self.total_duration_seconds:.2f} s)."
            )
        if not (MIN_DURATION_SECONDS <= shot_sum <= MAX_DURATION_SECONDS):
            raise ValueError(
                f"Shot list total duration ({shot_sum:.2f} s) must be between "
                f"{MIN_DURATION_SECONDS} and {MAX_DURATION_SECONDS} seconds."
            )

        words = count_spoken_words(self.script_lines)
        if words <= 0:
            raise ValueError("script_lines must contain spoken words.")
        wps = words / self.total_duration_seconds
        if wps > MAX_WORDS_PER_SECOND:
            raise ValueError(
                f"Spoken pace ({wps:.2f} words/s across {words} words in "
                f"{self.total_duration_seconds:.1f} s) exceeds {MAX_WORDS_PER_SECOND} words/s."
            )
        return self


class CallTokenUsageOut(BaseModel):
    stage: Literal["draft", "final", "repair"]
    attempt: int
    model: str
    input_tokens: int
    output_tokens: int
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0


class TokenUsageSummaryOut(BaseModel):
    input_tokens: int
    output_tokens: int
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0
    calls_count: int
    per_call: list[CallTokenUsageOut]


class SupportedLanguagesOut(BaseModel):
    required_language: str = "English"
    supported_languages: list[str]
    voice_verified_languages: list[str]
    all_configured_languages: list[str]
    prompt_version: str


class GenerateScriptOut(BaseModel):
    prompt_version: str
    model: str
    draft_model: str | None = None
    repair_attempts: int
    word_count: int
    words_per_second: float
    supported_languages: list[str]
    voice_verified_languages: list[str]
    token_usage: TokenUsageSummaryOut
    plan: GeneratedScriptPlan
