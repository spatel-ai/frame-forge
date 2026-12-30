"""Pydantic request and response schemas for the YouTube video pipeline."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

YouTubeTier = Literal["standard", "premium"]
YouTubePipeline = Literal["animated-explainer", "documentary-montage", "cinematic"]
# How the video is made (D-098): standard = one Claude call writes the animated page; studio =
# Claude Code runs OpenMontage's full pipeline (agent mode, D-093); cinematic = 3D film-like video,
# not built yet (needs a GPU). Separate from `tier` (premium is charged on failure) and from
# `pipeline` (the requested style).
YouTubeMode = Literal["standard", "studio", "cinematic"]
YouTubeStatus = Literal[
    "queued",
    "planning",
    "assets_ready",
    "rendering",
    "uploading",
    "completed",
    "failed",
    "cancelled",
    # Out of Claude's usage limit; waits for Continue with its credits held (D-110).
    "paused",
]


class YouTubeTierOut(BaseModel):
    id: YouTubeTier
    label: str
    description: str
    credits_per_30s: int


class YouTubePipelineOut(BaseModel):
    id: YouTubePipeline
    label: str
    description: str


class YouTubeModeOut(BaseModel):
    id: YouTubeMode
    label: str
    description: str
    available: bool


class YouTubeConfigOut(BaseModel):
    enabled: bool
    languages: list[str]
    modes: list[YouTubeModeOut]
    tiers: list[YouTubeTierOut]
    pipelines: list[YouTubePipelineOut]
    min_duration_seconds: int
    max_duration_seconds: int | None = None  # None: no maximum (D-108)
    render_runtime: str
    min_workers: int
    max_workers: int


class CreateYouTubeJobIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=10, max_length=4000)
    language: str = Field(default="English", min_length=1, max_length=32)
    pipeline: YouTubePipeline = "animated-explainer"
    tier: YouTubeTier = "standard"
    mode: YouTubeMode = "standard"
    # Over 60 s is made in parts (D-108); up to 5 minutes.
    # No product maximum (user, 2026-12-29, D-108): the credit balance limits the length. The
    # bound is only the database column's whole-number size.
    target_duration_seconds: int = Field(default=30, ge=15, le=2_147_483_647)

    @field_validator("prompt")
    @classmethod
    def _validate_prompt(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if len(cleaned) < 10 or len(cleaned.split()) < 2:
            raise ValueError(
                "Describe your YouTube video idea in at least 10 characters and 2 words."
            )
        return cleaned

    @field_validator("language")
    @classmethod
    def _strip_language(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned


def _clean_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.split())
    return cleaned or None


class SceneEditIn(BaseModel):
    """One scene of an edited video (D-106), in its new place. `narration` None keeps the
    scene's words; `instruction` asks for a change to the scene's animation."""

    model_config = ConfigDict(extra="forbid")

    source_index: int = Field(ge=1)
    narration: str | None = Field(default=None, max_length=1000)
    instruction: str | None = Field(default=None, max_length=500)

    @field_validator("narration", "instruction")
    @classmethod
    def _clean(cls, value: str | None) -> str | None:
        return _clean_optional_text(value)


class EditYouTubeJobIn(BaseModel):
    """The scenes of the edited video, in their order (a scene cannot be moved); a scene left
    out is removed. `video_instruction` is one change for the whole video (D-106)."""

    model_config = ConfigDict(extra="forbid")

    scenes: list[SceneEditIn] = Field(min_length=1, max_length=40)
    video_instruction: str | None = Field(default=None, max_length=500)

    @field_validator("video_instruction")
    @classmethod
    def _clean(cls, value: str | None) -> str | None:
        return _clean_optional_text(value)


class YouTubeSceneOut(BaseModel):
    index: int
    start_seconds: float
    end_seconds: float
    description: str
    narration: str
    # The scene's still picture for the edit page (D-106), served only to the video's owner.
    picture_url: str


class YouTubeScenesOut(BaseModel):
    scenes: list[YouTubeSceneOut]
    # False for a video told without a voice: its narration cannot be edited.
    has_narration: bool


class YouTubeProgressStepOut(BaseModel):
    """One step message for the customer (D-101): a fixed text, never a log line."""

    at: str
    text: str


class YouTubeJobOut(BaseModel):
    id: str
    status: YouTubeStatus
    tier: YouTubeTier
    pipeline: YouTubePipeline
    mode: YouTubeMode
    language: str
    prompt: str
    target_duration_seconds: int
    credits_held: int
    credits_captured: bool
    queue_position: int | None = None
    video_url: str | None = None
    error: str | None = None
    needs_review: bool = False
    # The newest step message, in every job (D-101).
    progress_latest: YouTubeProgressStepOut | None = None
    # When the worker started on the job, to show how long it has been working.
    progress_started_at: str | None = None
    # Every step, only in the single-job answer (GET /youtube/jobs/{id}).
    progress: list[YouTubeProgressStepOut] | None = None
    # When the customer archived the video; archived videos are never deleted (D-105).
    archived_at: str | None = None
    # Scene-by-scene edits (D-106): the video this one edits, and whether this one can be edited.
    edited_from_id: str | None = None
    editable: bool = False
    # A long video made in parts (D-108) has its part count; it has a Making-of page (D-109).
    part_count: int | None = None
    # A long video has a Making-of page from the moment it is queued (D-109).
    has_making_of: bool = False
    created_at: str
    updated_at: str


class YouTubePartPicturesOut(BaseModel):
    first: str
    middle: str
    last: str


class YouTubeMakingOfPartOut(BaseModel):
    index: int
    status: Literal["waiting", "making", "done", "stopped"]
    # Where the part sits in the finished video; null until the video is joined.
    start_seconds: float | None = None
    end_seconds: float | None = None
    narration: str
    # Null until the part is made.
    pictures: YouTubePartPicturesOut | None = None


class YouTubeMakingOfJoinOut(BaseModel):
    # The join between this part and the next one.
    after_part: int
    # The planned frame both parts meet on; empty when none was planned.
    moment: str


class YouTubeDrawingOut(BaseModel):
    id: str
    group: Literal["world", "characters", "vehicles", "crowd"]
    description: str
    picture_url: str


class YouTubeMakingOfOut(BaseModel):
    """How a long video was made (D-109): its parts, the join moments and the drawings made
    once for every part. Never errors, retries or instructions to Claude."""

    id: str
    prompt: str
    status: YouTubeStatus
    # None while the video is planned: no parts yet.
    part_count: int | None = None
    # While planned, the step it is on ("Writing the story"); None once it has parts.
    planning_step: str | None = None
    video_url: str | None = None
    parts: list[YouTubeMakingOfPartOut]
    joins: list[YouTubeMakingOfJoinOut]
    # Empty for a 3D (Cinematic) video, whose world is not a set of drawings.
    drawings: list[YouTubeDrawingOut]


class YouTubeJobListOut(BaseModel):
    items: list[YouTubeJobOut]


class YouTubeQueueStatsOut(BaseModel):
    queued: int
    active: int
    desired_workers: int
    min_workers: int
    max_workers: int


YouTubeScheduleStatus = Literal["active", "completed", "failed"]


class CreateYouTubeScheduleIn(CreateYouTubeJobIn):
    """A YouTube job request plus when to run it (D-089)."""

    # Schedules keep their 3-minute limit (D-108).
    target_duration_seconds: int = Field(default=30, ge=15, le=180)
    run_at: datetime = Field(
        description="When to run, ISO 8601 with a time zone, e.g. 2026-12-18T09:00:00+05:30."
    )
    repeat_every_minutes: int | None = Field(
        default=None,
        ge=15,
        le=60 * 24 * 365,
        description="Repeat interval in minutes (15 or more). Omit for a one-time run.",
    )

    @field_validator("run_at")
    @classmethod
    def _require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Include a time zone, for example 2026-12-18T09:00:00+05:30.")
        return value


class YouTubeScheduleOut(BaseModel):
    id: str
    status: YouTubeScheduleStatus
    prompt: str
    language: str
    pipeline: YouTubePipeline
    tier: YouTubeTier
    mode: YouTubeMode
    target_duration_seconds: int
    next_run_at: str
    repeat_every_minutes: int | None = None
    runs_count: int
    last_run_at: str | None = None
    last_job_id: str | None = None
    last_error: str | None = None
    created_at: str
    updated_at: str


class YouTubeScheduleListOut(BaseModel):
    items: list[YouTubeScheduleOut]
